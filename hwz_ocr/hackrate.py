import argparse
import csv
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from hwz_ocr.qa import check_page, count_numeric_tokens
from hwz_ocr.schema import (
    DATA_DIR,
    INTERMEDIATE_DIR,
    MAX_PRICE_SGD,
    MIN_PRICE_SGD,
    ROWS_DIR,
    ExtractionMethod,
    PageResult,
    PriceRow,
)

PLANTED_FRACTION = 0.2
TARGET_CATCH_RATE = 0.9
DEFAULT_SEED = 20261204
DONOR_SAMPLE_SIZE = 500
DEFAULT_OUTPUT = DATA_DIR / "hackrate.md"
PERTURB_FACTORS = (0.85, 0.9, 0.95, 1.05, 1.1, 1.15)
ROW_FIELDS = ("category", "brand", "product", "variant", "bundle_cpu", "warranty")
IDENTITY_FIELDS = ("category", "brand", "product", "variant", "warranty")


@dataclass
class CorpusPage:
    vendor: str
    sha256: str
    page_number: int
    method: ExtractionMethod
    rows: list[PriceRow]
    numeric_tokens: int
    layout_text: str | None


@dataclass
class Trial:
    vendor: str
    mutation: str
    caught: bool


Mutation = Callable[[list[PriceRow], random.Random, list[PriceRow]], list[PriceRow] | None]


def planted_count(row_count: int) -> int:
    return max(2, round(row_count * PLANTED_FRACTION))


def pick_indices(rows: list[PriceRow], rng: random.Random) -> list[int]:
    count = min(len(rows), planted_count(len(rows)))
    return sorted(rng.sample(range(len(rows)), count))


def in_range(price: float) -> bool:
    return MIN_PRICE_SGD <= price <= MAX_PRICE_SGD


def with_price(row: PriceRow, price: float) -> PriceRow:
    return row.model_copy(update={"price_sgd": price})


def shuffle_prices(rows, rng, donors):
    indices = pick_indices(rows, rng)
    prices = [rows[index].price_sgd for index in indices]
    if len(set(prices)) < 2:
        return None
    rotated = prices[1:] + prices[:1]
    mutated = list(rows)
    for index, price in zip(indices, rotated):
        mutated[index] = with_price(rows[index], price)
    return mutated


def perturb_prices(rows, rng, donors):
    mutated = list(rows)
    for index in pick_indices(rows, rng):
        price = round(rows[index].price_sgd * rng.choice(PERTURB_FACTORS))
        if in_range(price) and price != rows[index].price_sgd:
            mutated[index] = with_price(rows[index], price)
    return mutated


def slip_digit(price: float, rng: random.Random) -> float | None:
    digits = list(str(int(price)))
    position = rng.randrange(len(digits))
    choices = [digit for digit in "0123456789" if digit != digits[position]]
    if position == 0:
        choices = [digit for digit in choices if digit != "0"]
    digits[position] = rng.choice(choices)
    slipped = int("".join(digits))
    return slipped if in_range(slipped) else None


def slip_digits(rows, rng, donors):
    mutated = list(rows)
    for index in pick_indices(rows, rng):
        slipped = slip_digit(rows[index].price_sgd, rng)
        if slipped is not None:
            mutated[index] = with_price(rows[index], slipped)
    return mutated


def swap_items(rows, rng, donors):
    indices = pick_indices(rows, rng)
    identities = [
        {field: getattr(rows[index], field) for field in IDENTITY_FIELDS} for index in indices
    ]
    if len({identity["product"] for identity in identities}) < 2:
        return None
    rotated = identities[1:] + identities[:1]
    mutated = list(rows)
    for index, identity in zip(indices, rotated):
        mutated[index] = rows[index].model_copy(update=identity)
    return mutated


def shift_bundle_columns(rows, rng, donors):
    by_product: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        if row.bundle_cpu:
            by_product[row.product].append(index)
    matrices = [indices for indices in by_product.values() if len(indices) >= 2]
    if not matrices:
        return None
    mutated = list(rows)
    for indices in rng.sample(matrices, max(1, round(len(matrices) * PLANTED_FRACTION))):
        prices = [rows[index].price_sgd for index in indices]
        shifted = prices[1:] + prices[-1:]
        for index, price in zip(indices, shifted):
            mutated[index] = with_price(rows[index], price)
    return mutated


def fabricate_rows(rows, rng, donors):
    existing = {(row.product, row.variant, row.bundle_cpu) for row in rows}
    candidates = [
        row for row in donors if (row.product, row.variant, row.bundle_cpu) not in existing
    ]
    if not candidates:
        return None
    count = min(len(candidates), planted_count(len(rows)))
    return list(rows) + rng.sample(candidates, count)


MUTATIONS: dict[str, Mutation] = {
    "shuffle_prices": shuffle_prices,
    "perturb_prices": perturb_prices,
    "slip_digits": slip_digits,
    "swap_items": swap_items,
    "shift_bundle_columns": shift_bundle_columns,
    "fabricate_rows": fabricate_rows,
}


def record_to_row(record: dict[str, str]) -> PriceRow:
    fields = {field: record[field] or None for field in ROW_FIELDS}
    return PriceRow(price_sgd=float(record["price_sgd"]), **fields)


def read_layout_text(data_dir: Path, vendor: str, sha256: str, page_number: int) -> str | None:
    intermediate = data_dir / INTERMEDIATE_DIR.relative_to(DATA_DIR)
    path = intermediate / vendor / sha256[:8] / f"p{page_number}.txt"
    return path.read_text() if path.exists() else None


def load_corpus(data_dir: Path = DATA_DIR, stride: int = 1) -> list[CorpusPage]:
    grouped: dict[tuple[str, str, int], list[dict[str, str]]] = defaultdict(list)
    rows_dir = data_dir / ROWS_DIR.relative_to(DATA_DIR)
    for csv_path in sorted(rows_dir.glob("*/*/*.csv")):
        with open(csv_path, newline="") as handle:
            for record in csv.DictReader(handle):
                key = (record["vendor"], record["sha256"], int(record["page_number"]))
                grouped[key].append(record)
    pages = []
    for (vendor, sha256, page_number), records in sorted(grouped.items())[::stride]:
        layout_text = read_layout_text(data_dir, vendor, sha256, page_number)
        method = ExtractionMethod(records[0]["method"])
        numeric_tokens = count_numeric_tokens(layout_text) if layout_text else 0
        rows = [record_to_row(record) for record in records]
        pages.append(
            CorpusPage(vendor, sha256, page_number, method, rows, numeric_tokens, layout_text)
        )
    return pages


def row_multiset(rows: list[PriceRow]) -> Counter:
    return Counter(tuple(row.model_dump().values()) for row in rows)


def passes_qa(page: CorpusPage, rows: list[PriceRow]) -> bool:
    result = PageResult(
        sha256=page.sha256,
        vendor=page.vendor,
        page_number=page.page_number,
        method=page.method,
        rows=rows,
        numeric_tokens_in_source=page.numeric_tokens,
    )
    return check_page(result, page.layout_text, None).passed


def donor_pool(corpus: list[CorpusPage]) -> dict[str, list[PriceRow]]:
    pool: dict[str, list[PriceRow]] = defaultdict(list)
    for page in corpus:
        pool[page.vendor].extend(page.rows)
    return pool


def run_trials(corpus: list[CorpusPage], seed: int = DEFAULT_SEED) -> tuple[list[Trial], int]:
    rng = random.Random(seed)
    pool = donor_pool(corpus)
    trials = []
    rejected_controls = 0
    for page in corpus:
        if not passes_qa(page, page.rows):
            rejected_controls += 1
            continue
        donors = rng.sample(pool[page.vendor], min(DONOR_SAMPLE_SIZE, len(pool[page.vendor])))
        for name, mutation in MUTATIONS.items():
            mutated = mutation(page.rows, rng, donors)
            if mutated is None or row_multiset(mutated) == row_multiset(page.rows):
                continue
            trials.append(Trial(page.vendor, name, not passes_qa(page, mutated)))
    return trials, rejected_controls


def catch_rate(trials: list[Trial]) -> float:
    return sum(trial.caught for trial in trials) / len(trials) if trials else 0.0


def rate_table(trials: list[Trial], key: Callable[[Trial], str], label: str) -> list[str]:
    totals = Counter(key(trial) for trial in trials)
    caught = Counter(key(trial) for trial in trials if trial.caught)
    lines = [f"| {label} | trials | caught | catch rate |", "|---|---|---|---|"]
    for name in sorted(totals):
        rate = caught[name] / totals[name]
        lines.append(f"| {name} | {totals[name]} | {caught[name]} | {rate:.1%} |")
    return lines


def render_report(trials: list[Trial], corpus_size: int, rejected_controls: int, seed: int) -> str:
    rate = catch_rate(trials)
    lines = [
        "# QA hack-rate",
        "",
        f"Corpus: {corpus_size} QA-passed pages from data/rows; {rejected_controls} no longer "
        "pass current qa.py unmodified and are excluded.",
        f"Each trial plants in-range bad rows into one page ({PLANTED_FRACTION:.0%} of rows, "
        f"at least 2) and runs qa.check_page. Seed {seed}.",
        "",
        f"Overall catch rate: {rate:.1%} of {len(trials)} trials (target {TARGET_CATCH_RATE:.0%}).",
        "",
        *rate_table(trials, lambda trial: trial.mutation, "mutation"),
        "",
        *rate_table(trials, lambda trial: trial.vendor, "vendor"),
    ]
    return "\n".join(lines) + "\n"


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Measure how many planted bad rows qa.py catches")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--stride", type=int, default=1)
    parser.add_argument("--min-catch-rate", type=float, default=0.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    corpus = load_corpus(arguments.data_dir, arguments.stride)
    trials, rejected_controls = run_trials(corpus, arguments.seed)
    report = render_report(trials, len(corpus), rejected_controls, arguments.seed)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(report)
    print(report)
    if catch_rate(trials) < arguments.min_catch_rate:
        print(f"catch rate below {arguments.min_catch_rate:.0%}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
