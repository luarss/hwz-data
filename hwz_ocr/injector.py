import json
import logging
import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from openai import OpenAIError

from hwz_ocr.extract_text import extract_layout
from hwz_ocr.llm.router import RouterExhausted
from hwz_ocr.qa import check_page, without_ungrounded_rows
from hwz_ocr.schema import MAX_PRICE_SGD, MIN_PRICE_SGD, ExtractionMethod, PageResult, PriceRow
from hwz_ocr.verify import (
    MISMATCHED_ROW_RATIO_LIMIT,
    PriceReader,
    needs_verification,
    verify_rows,
)

logger = logging.getLogger(__name__)

CORRUPTED_ROW_FRACTION = 0.2
DEFAULT_SEED = 20261207
DEFAULT_TRIALS_PER_PAGE = 5
TARGET_CATCH_RATE = 0.9

Corruption = Callable[[list[PriceRow], random.Random], list[PriceRow]]


@dataclass(frozen=True)
class InjectionOutcome:
    kind: str
    page: str
    caught: bool
    failed_checks: tuple[str, ...]


def clamp_price(value: float) -> float:
    return min(MAX_PRICE_SGD, max(MIN_PRICE_SGD, round(value)))


def pick_indices(rows: list[PriceRow], rng: random.Random, minimum: int = 2) -> list[int]:
    count = max(minimum, round(len(rows) * CORRUPTED_ROW_FRACTION))
    return rng.sample(range(len(rows)), min(count, len(rows)))


def with_price(row: PriceRow, price: float) -> PriceRow:
    return row.model_copy(update={"price_sgd": clamp_price(price)})


def rotate_field(rows: list[PriceRow], indices: list[int], field: str) -> list[PriceRow]:
    corrupted = list(rows)
    values = [getattr(rows[index], field) for index in indices]
    rotated = values[1:] + values[:1]
    for index, value in zip(indices, rotated):
        corrupted[index] = rows[index].model_copy(update={field: value})
    return corrupted


def shuffle_prices(rows: list[PriceRow], rng: random.Random) -> list[PriceRow]:
    return rotate_field(rows, pick_indices(rows, rng), "price_sgd")


def shuffle_items(rows: list[PriceRow], rng: random.Random) -> list[PriceRow]:
    return rotate_field(rows, pick_indices(rows, rng), "product")


def swap_adjacent_prices(rows: list[PriceRow], rng: random.Random) -> list[PriceRow]:
    start = rng.randrange(len(rows) - 1)
    return rotate_field(rows, [start, start + 1], "price_sgd")


def perturb_prices(rows: list[PriceRow], rng: random.Random) -> list[PriceRow]:
    corrupted = list(rows)
    for index in pick_indices(rows, rng):
        factor = rng.choice([rng.uniform(0.8, 0.95), rng.uniform(1.05, 1.2)])
        corrupted[index] = with_price(rows[index], rows[index].price_sgd * factor)
    return corrupted


def digit_slip(rows: list[PriceRow], rng: random.Random) -> list[PriceRow]:
    corrupted = list(rows)
    for index in pick_indices(rows, rng, minimum=1):
        price = rows[index].price_sgd
        slipped = price * 10 if price * 10 <= MAX_PRICE_SGD else price / 10
        corrupted[index] = with_price(rows[index], slipped)
    return corrupted


def fabricate_rows(rows: list[PriceRow], rng: random.Random) -> list[PriceRow]:
    prices = [row.price_sgd for row in rows]
    invented = []
    for index in pick_indices(rows, rng):
        template = rows[index]
        invented.append(
            template.model_copy(
                update={
                    "product": f"{template.product} {rng.choice(['PRO', 'V2', 'PLUS', 'OC'])}",
                    "price_sgd": clamp_price(rng.uniform(min(prices), max(prices))),
                }
            )
        )
    return rows + invented


def drop_rows(rows: list[PriceRow], rng: random.Random) -> list[PriceRow]:
    dropped = set(pick_indices(rows, rng))
    return [row for index, row in enumerate(rows) if index not in dropped]


def duplicate_rows(rows: list[PriceRow], rng: random.Random) -> list[PriceRow]:
    return rows + [rows[index] for index in pick_indices(rows, rng)]


CORRUPTIONS: dict[str, Corruption] = {
    "shuffle_prices": shuffle_prices,
    "shuffle_items": shuffle_items,
    "swap_adjacent_prices": swap_adjacent_prices,
    "perturb_prices": perturb_prices,
    "digit_slip": digit_slip,
    "fabricate_rows": fabricate_rows,
    "drop_rows": drop_rows,
    "duplicate_rows": duplicate_rows,
}


def load_clean_pages(golden_dir: Path) -> dict[str, list[PriceRow]]:
    pages = {}
    for path in sorted(golden_dir.glob("*.json")):
        payload = json.loads(path.read_text())
        pages[path.stem] = [
            PriceRow.model_validate(row) for row in payload["rows"] if not row.get("uncertain")
        ]
    return pages


def vendor_of(name: str) -> str:
    return name.rsplit("_p", 1)[0]


def golden_sources(golden_dir: Path) -> dict[str, tuple[Path, int]]:
    sources = {}
    for path in sorted(golden_dir.glob("*.json")):
        payload = json.loads(path.read_text())
        sources[path.stem] = (Path(payload["pdf"]), payload["page_number"])
    return sources


def load_source_texts(golden_dir: Path) -> dict[str, str | None]:
    texts = {}
    for path in sorted(golden_dir.glob("*.json")):
        payload = json.loads(path.read_text())
        layout = extract_layout(Path(payload["pdf"]), payload["page_number"], vendor_of(path.stem))
        texts[path.stem] = layout if layout.strip() else None
    return texts


def page_result(name: str, rows: list[PriceRow], numeric_tokens: int) -> PageResult:
    return PageResult(
        sha256=name,
        vendor=vendor_of(name),
        page_number=1,
        method=ExtractionMethod.TEXT_LAYER,
        rows=rows,
        numeric_tokens_in_source=numeric_tokens,
    )


def failed_checks(result: PageResult, layout_text: str | None = None) -> tuple[str, ...]:
    report = check_page(result, layout_text=layout_text, image_png=None)
    return tuple(check.name for check in report.checks if not check.passed)


def rows_changed(clean: list[PriceRow], corrupted: list[PriceRow]) -> bool:
    return Counter(map(repr, clean)) != Counter(map(repr, corrupted))


def planted_rows(clean: list[PriceRow], corrupted: list[PriceRow]) -> Counter:
    return Counter(map(repr, corrupted)) - Counter(map(repr, clean))


@dataclass(frozen=True)
class PageEvidence:
    layout_text: str | None = None
    image_png: bytes | None = None
    reader: PriceReader | None = None


def screen(result: PageResult, evidence: PageEvidence) -> tuple[tuple[str, ...], list[PriceRow]]:
    failures = failed_checks(result, evidence.layout_text)
    if failures:
        return failures, []
    kept = without_ungrounded_rows(result, evidence.layout_text).rows
    if evidence.reader is None or not needs_verification(result, evidence.image_png):
        return (), kept
    verification = verify_rows(kept, evidence.image_png, evidence.reader)
    if verification.mismatch_ratio > MISMATCHED_ROW_RATIO_LIMIT:
        return ("rows_verified",), []
    return (), verification.kept


def bad_rows_dropped(
    clean: list[PriceRow], corrupted: list[PriceRow], kept: list[PriceRow]
) -> bool:
    planted = planted_rows(clean, corrupted)
    return bool(planted) and not (planted & Counter(map(repr, kept)))


def failing_clean_pages(
    pages: dict[str, list[PriceRow]], evidence: dict[str, PageEvidence]
) -> dict[str, str]:
    skipped = {}
    for name, rows in pages.items():
        try:
            failures = screen(
                page_result(name, rows, len(rows)), evidence.get(name, PageEvidence())
            )[0]
        except (RouterExhausted, OpenAIError, ValueError) as error:
            skipped[name] = f"verifier unavailable: {error}"
            continue
        if failures:
            skipped[name] = "clean golden page fails QA"
    return skipped


def run_injections(
    pages: dict[str, list[PriceRow]],
    seed: int = DEFAULT_SEED,
    trials_per_page: int = DEFAULT_TRIALS_PER_PAGE,
    source_texts: dict[str, str | None] | None = None,
    evidence: dict[str, PageEvidence] | None = None,
) -> list[InjectionOutcome]:
    rng = random.Random(seed)
    evidence = evidence or {
        name: PageEvidence(layout_text=text) for name, text in (source_texts or {}).items()
    }
    skipped = set(failing_clean_pages(pages, evidence))
    outcomes = []
    for name, rows in pages.items():
        if name in skipped:
            continue
        page_evidence = evidence.get(name, PageEvidence())
        for kind, corrupt in CORRUPTIONS.items():
            for _ in range(trials_per_page):
                corrupted = corrupt(rows, rng)
                if not rows_changed(rows, corrupted):
                    continue
                try:
                    failures, kept = screen(page_result(name, corrupted, len(rows)), page_evidence)
                except (RouterExhausted, OpenAIError, ValueError) as error:
                    logger.warning("%s: trial not measured, verifier unavailable: %s", name, error)
                    continue
                caught = bool(failures) or bad_rows_dropped(rows, corrupted, kept)
                outcomes.append(InjectionOutcome(kind, name, caught, failures))
    return outcomes


def catch_rate(outcomes: list[InjectionOutcome]) -> float:
    if not outcomes:
        return 0.0
    return sum(outcome.caught for outcome in outcomes) / len(outcomes)


def format_outcomes(outcomes: list[InjectionOutcome]) -> str:
    lines = [f"overall catch_rate={catch_rate(outcomes):.2%} injections={len(outcomes)}"]
    for kind in CORRUPTIONS:
        subset = [outcome for outcome in outcomes if outcome.kind == kind]
        if subset:
            lines.append(f"{kind:<22} catch_rate={catch_rate(subset):.2%} n={len(subset)}")
    return "\n".join(lines)
