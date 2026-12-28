import argparse
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from hwz_ocr import coverage, injector, requalify
from hwz_ocr.extract_text import SIMPLE_TEXT_VENDORS, extract_layout
from hwz_ocr.manifest import (
    PAGE_STATE_PATH,
    load_manifest,
    pending_pages,
    record_page_status,
    save_manifest,
    scan_downloads,
)
from hwz_ocr.output import (
    build_rollup,
    sha_prefix,
    subdir,
    write_page_rows,
    write_quarantine,
)
from hwz_ocr.parsers import bizgram, parse_rows, techdeals
from hwz_ocr.pdf_probe import render_page_png
from hwz_ocr.schema import (
    DATA_DIR,
    DOWNLOADS_DIR,
    INTERMEDIATE_DIR,
    MANIFEST_PATH,
    MATRIX_VENDORS,
    MAX_PRICE_SGD,
    MIN_PRICE_SGD,
    PRICES_DIR,
    ROLLUP_PATH,
    ExtractionMethod,
    ManifestEntry,
    PageResult,
    PageStatus,
    PriceRow,
)

INTEGER_TOKEN = re.compile(r"(?<![\d.])\d+(?![\d.])")
MIN_PAGE_TEXT_CHARS = 50
COVERAGE_BASELINE_PATH = DATA_DIR / "coverage_baseline.json"
GOLDEN_DIR = Path("tests") / "golden"
WORD_PARSED_VENDORS = frozenset({"dynacore"})


@dataclass
class PageSource:
    layout_text: str | None = None
    image_png: bytes | None = None


@dataclass
class ProcessTotals:
    statuses: Counter = field(default_factory=Counter)
    rows: int = 0


def manifest_path_for(data_dir: Path) -> Path:
    return subdir(data_dir, MANIFEST_PATH)


def page_state_path_for(data_dir: Path) -> Path:
    return subdir(data_dir, PAGE_STATE_PATH)


def count_numeric_tokens(text: str | None) -> int:
    if not text:
        return 0
    try:
        from hwz_ocr.qa import count_numeric_tokens as qa_count_numeric_tokens
    except ImportError:
        return sum(
            1
            for token in INTEGER_TOKEN.findall(text)
            if MIN_PRICE_SGD <= int(token) <= MAX_PRICE_SGD
        )
    return qa_count_numeric_tokens(text)


def intermediate_dir_for(entry: ManifestEntry, data_dir: Path) -> Path:
    return subdir(data_dir, INTERMEDIATE_DIR) / entry.vendor / sha_prefix(entry.sha256)


def write_intermediate(entry: ManifestEntry, data_dir: Path, filename: str, content: str) -> None:
    directory = intermediate_dir_for(entry, data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_text(content)


def has_usable_text(layout_text: str) -> bool:
    return sum(1 for character in layout_text if not character.isspace()) >= MIN_PAGE_TEXT_CHARS


def load_page_source(
    entry: ManifestEntry, page_number: int, data_dir: Path, use_llm: bool
) -> PageSource:
    pdf_path = Path(entry.paths[0])
    if entry.has_text_layer:
        layout_text = extract_layout(pdf_path, page_number, vendor=entry.vendor)
        if has_usable_text(layout_text):
            write_intermediate(entry, data_dir, f"p{page_number}.txt", layout_text)
            return PageSource(layout_text=layout_text)
    if not use_llm:
        return PageSource()
    return PageSource(image_png=render_page_png(pdf_path, page_number))


def call_llm(entry: ManifestEntry, page_number: int, source: PageSource) -> PageResult | None:
    try:
        from hwz_ocr.structure import structure_page
    except ImportError as error:
        print(f"  llm unavailable: {error}", file=sys.stderr)
        return None
    result = structure_page(
        vendor=entry.vendor,
        sha256=entry.sha256,
        page_number=page_number,
        layout_text=source.layout_text,
        image_png=source.image_png,
        numeric_tokens_in_source=count_numeric_tokens(source.layout_text),
    )
    if result.status == PageStatus.PENDING:
        return None
    return result


def text_parser_rows(entry: ManifestEntry, page_number: int, layout_text: str) -> list[PriceRow]:
    if entry.vendor == "techdeals":
        return techdeals.parse_page(Path(entry.paths[0]), page_number)
    return parse_rows(layout_text, entry.vendor)


def try_text_parser(entry: ManifestEntry, page_number: int, layout_text: str) -> PageResult | None:
    rows = text_parser_rows(entry, page_number, layout_text)
    if not rows:
        return None
    return PageResult(
        sha256=entry.sha256,
        vendor=entry.vendor,
        page_number=page_number,
        method=ExtractionMethod.TEXT_LAYER,
        rows=rows,
        numeric_tokens_in_source=count_numeric_tokens(layout_text),
    )


def try_word_parser(entry: ManifestEntry, page_number: int, layout_text: str) -> PageResult | None:
    from hwz_ocr.parsers.dynacore import parse_pdf_page

    rows = parse_pdf_page(Path(entry.paths[0]), page_number)
    if not rows:
        return None
    return PageResult(
        sha256=entry.sha256,
        vendor=entry.vendor,
        page_number=page_number,
        method=ExtractionMethod.TEXT_LAYER,
        rows=rows,
        numeric_tokens_in_source=count_numeric_tokens(layout_text),
    )


def deterministic_result(
    entry: ManifestEntry, page_number: int, source: PageSource
) -> PageResult | None:
    if source.layout_text is None:
        return None
    if entry.vendor == bizgram.VENDOR:
        return bizgram.parse_result(entry, page_number, source.layout_text)
    if entry.vendor in WORD_PARSED_VENDORS:
        return try_word_parser(entry, page_number, source.layout_text)
    if entry.vendor in MATRIX_VENDORS:
        return None
    return try_text_parser(entry, page_number, source.layout_text)


def llm_result(
    entry: ManifestEntry, page_number: int, source: PageSource, use_llm: bool
) -> PageResult | None:
    if not use_llm:
        return None
    result = call_llm(entry, page_number, source)
    if result is None:
        return None
    return apply_qa(result, source)


def extract_page(
    entry: ManifestEntry, page_number: int, source: PageSource, use_llm: bool
) -> PageResult | None:
    parsed = deterministic_result(entry, page_number, source)
    if parsed is None:
        return llm_result(entry, page_number, source, use_llm)
    parsed = apply_qa(parsed, source)
    if parsed.status != PageStatus.QUARANTINED:
        return parsed
    return llm_result(entry, page_number, source, use_llm)


def failed_checks_reason(report) -> str:
    failures = [check for check in report.checks if not check.passed]
    return "; ".join(
        f"{check.name}: {check.detail}" if check.detail else check.name for check in failures
    )


def verify_against_image(result: PageResult, image_png: bytes | None) -> PageResult:
    from hwz_ocr.verify import apply_verification, needs_verification, router_reader

    if not needs_verification(result, image_png):
        return result
    from hwz_ocr.structure import default_router

    return apply_verification(result, image_png, router_reader(default_router()))


def apply_qa(result: PageResult, source: PageSource) -> PageResult:
    if result.status == PageStatus.QUARANTINED:
        return result
    try:
        from hwz_ocr.qa import check_page
    except ImportError:
        return result
    report = check_page(result, source.layout_text, source.image_png)
    from hwz_ocr.qa import only_salvageable_failures, without_ungrounded_rows

    if report.passed or only_salvageable_failures(report):
        filtered = without_ungrounded_rows(result, source.layout_text)
        if len(filtered.rows) != len(result.rows):
            report = check_page(filtered, source.layout_text, source.image_png)
        if report.passed and filtered.rows:
            return verify_against_image(filtered, source.image_png)
    return result.model_copy(
        update={
            "status": PageStatus.QUARANTINED,
            "quarantine_reason": failed_checks_reason(report),
        }
    )


def persist_result(entry: ManifestEntry, result: PageResult, data_dir: Path) -> None:
    if result.raw_response is not None:
        write_intermediate(entry, data_dir, f"p{result.page_number}.llm.json", result.raw_response)
    if result.status == PageStatus.QUARANTINED:
        write_quarantine(entry, result, data_dir)
    else:
        write_page_rows(entry, result, data_dir)


def describe_page(entry: ManifestEntry, page_number: int, result: PageResult | None) -> str:
    prefix = f"{entry.vendor:<10} {entry.month} {sha_prefix(entry.sha256)} p{page_number:<3}"
    if result is None:
        return f"{prefix} pending"
    line = f"{prefix} {result.status} {result.method} rows={len(result.rows)}"
    if result.quarantine_reason:
        line += f" reason={result.quarantine_reason}"
    return line


def process_page(
    entry: ManifestEntry, page_number: int, data_dir: Path, use_llm: bool
) -> PageResult | None:
    source = load_page_source(entry, page_number, data_dir, use_llm)
    result = extract_page(entry, page_number, source, use_llm)
    if result is None:
        return None
    persist_result(entry, result, data_dir)
    record_page_status(entry, page_number, result.status, page_state_path_for(data_dir))
    return result


def parseable_without_llm(entry: ManifestEntry) -> bool:
    parseable = SIMPLE_TEXT_VENDORS | WORD_PARSED_VENDORS | {bizgram.VENDOR}
    return entry.has_text_layer and entry.vendor in parseable


def select_entries(
    manifest: dict[str, ManifestEntry], vendor: str | None, sha: str | None, use_llm: bool
) -> list[ManifestEntry]:
    selected = [
        entry
        for entry in manifest.values()
        if (vendor is None or entry.vendor == vendor)
        and (sha is None or entry.sha256.startswith(sha))
        and (use_llm or parseable_without_llm(entry))
    ]
    return sorted(selected, key=lambda entry: (entry.vendor, entry.month, entry.sha256))


def run_scan(arguments: argparse.Namespace) -> int:
    manifest_path = manifest_path_for(arguments.data_dir)
    manifest = scan_downloads(arguments.downloads_dir, load_manifest(manifest_path))
    save_manifest(manifest, manifest_path)
    file_count = sum(len(entry.paths) for entry in manifest.values())
    print(f"scanned {file_count} files, {len(manifest)} unique pdfs")
    return 0


def queue_key(entry: ManifestEntry, page_number: int) -> tuple[str, str, str, int]:
    return entry.vendor, entry.month, entry.sha256, page_number


def page_cursor(entry: ManifestEntry, page_number: int) -> str:
    return f"{entry.sha256}:{page_number}"


def cursor_key(cursor: str, manifest: dict[str, ManifestEntry]) -> tuple[str, str, str, int]:
    sha256, page_number = cursor.rsplit(":", 1)
    return queue_key(manifest[sha256], int(page_number))


def page_queue(arguments: argparse.Namespace, manifest: dict[str, ManifestEntry]):
    state_path = page_state_path_for(arguments.data_dir)
    entries = select_entries(manifest, arguments.vendor, arguments.sha, not arguments.no_llm)
    after = cursor_key(arguments.after, manifest) if arguments.after else None
    for entry in entries:
        for page_number in pending_pages(entry, state_path, arguments.retry_quarantined):
            if after is None or queue_key(entry, page_number) > after:
                yield entry, page_number


def counted_toward_budget(totals: ProcessTotals, use_llm: bool) -> int:
    if use_llm:
        return sum(totals.statuses.values())
    return totals.statuses[PageStatus.DONE] + totals.statuses[PageStatus.QUARANTINED]


def budget_exhausted(totals: ProcessTotals, use_llm: bool, max_pages: int | None) -> bool:
    return max_pages is not None and counted_toward_budget(totals, use_llm) >= max_pages


def run_process(arguments: argparse.Namespace) -> int:
    manifest_path = manifest_path_for(arguments.data_dir)
    manifest = load_manifest(manifest_path)
    use_llm = not arguments.no_llm
    totals = ProcessTotals()
    last_page = ""
    minutes = getattr(arguments, "budget_minutes", 0) or 0
    deadline = time.monotonic() + minutes * 60 if minutes else None
    for entry, page_number in page_queue(arguments, manifest):
        if budget_exhausted(totals, use_llm, arguments.max_pages):
            break
        if deadline is not None and time.monotonic() >= deadline:
            print(f"time budget of {minutes} minutes reached; stopping before next page")
            break
        result = process_page(entry, page_number, arguments.data_dir, use_llm)
        print(describe_page(entry, page_number, result), flush=True)
        totals.statuses[result.status if result else PageStatus.PENDING] += 1
        totals.rows += len(result.rows) if result else 0
        if result:
            last_page = page_cursor(entry, page_number)
        save_manifest(manifest, manifest_path)
    print(
        f"total pages={sum(totals.statuses.values())} "
        f"done={totals.statuses[PageStatus.DONE]} "
        f"quarantined={totals.statuses[PageStatus.QUARANTINED]} "
        f"pending={totals.statuses[PageStatus.PENDING]} rows={totals.rows}"
    )
    print(f"last_page={last_page}")
    return 0


def run_rollup(arguments: argparse.Namespace) -> int:
    rollup_path = subdir(arguments.data_dir, ROLLUP_PATH)
    build_rollup(arguments.data_dir, rollup_path)
    print(f"rollup written to {rollup_path}")
    return 0


def pages_todo(entry: ManifestEntry) -> int:
    return max(0, entry.page_count - entry.pages_done - entry.pages_quarantined)


def summarize(entries: list[ManifestEntry]) -> str:
    files = sum(len(entry.paths) for entry in entries)
    pages = sum(entry.page_count for entry in entries)
    done = sum(entry.pages_done for entry in entries)
    quarantined = sum(entry.pages_quarantined for entry in entries)
    todo = sum(pages_todo(entry) for entry in entries)
    completed = sum(1 for entry in entries if entry.completed)
    return (
        f"files={files} unique={len(entries)} pages={pages} done={done} "
        f"quarantined={quarantined} todo={todo} completed_pdfs={completed}"
    )


def run_stats(arguments: argparse.Namespace) -> int:
    manifest = load_manifest(manifest_path_for(arguments.data_dir))
    entries = list(manifest.values())
    print(f"{'total':<10} {summarize(entries)}")
    for vendor in sorted({entry.vendor for entry in entries}):
        vendor_entries = [entry for entry in entries if entry.vendor == vendor]
        print(f"{vendor:<10} {summarize(vendor_entries)}")
    print(f"total_pending={sum(pages_todo(entry) for entry in entries)}")
    return 0


def run_coverage(arguments: argparse.Namespace) -> int:
    prices_dir = subdir(arguments.data_dir, PRICES_DIR)
    manifest = load_manifest(manifest_path_for(arguments.data_dir))
    report = coverage.build_report(arguments.downloads_dir, prices_dir, manifest)
    print(coverage.format_report(report))
    if arguments.update_baseline:
        baseline = coverage.load_baseline(arguments.baseline) | set(report.covered)
        coverage.save_baseline(arguments.baseline, baseline)
        print(f"baseline written to {arguments.baseline} ({len(baseline)} months)")
        return 0
    if arguments.no_drop:
        dropped = coverage.dropped_months(report, coverage.load_baseline(arguments.baseline))
        for month in dropped:
            print(f"dropped {month}")
        return 1 if dropped else 0
    return 1 if report.missing else 0


def run_requalify(arguments: argparse.Namespace) -> int:
    manifest_path = manifest_path_for(arguments.data_dir)
    manifest = load_manifest(manifest_path)
    vendor = arguments.vendor
    before = requalify.quarantine_share(manifest, vendor, 0)
    report = requalify.requalify(
        manifest,
        arguments.data_dir,
        page_state_path_for(arguments.data_dir),
        vendor=vendor,
        dry_run=arguments.dry_run,
        demote_failing=arguments.demote_failing,
    )
    released = sum(report.requalified.values()) if arguments.dry_run else 0
    if not arguments.dry_run:
        save_manifest(manifest, manifest_path)
    after = requalify.quarantine_share(manifest, vendor, released)
    print(requalify.format_report(report, arguments.dry_run, before, after))
    return 0


def run_audit(arguments: argparse.Namespace) -> int:
    from hwz_ocr import audit

    print(audit.format_audit(audit.audit(arguments.data_dir, arguments.vendor)))
    return 0


def run_replay(arguments: argparse.Namespace) -> int:
    from hwz_ocr import replay

    print(replay.format_replay(replay.replay(arguments.data_dir, arguments.vendor)))
    return 0


def scanned_page_evidence(golden_dir: Path) -> dict[str, injector.PageEvidence]:
    from hwz_ocr.llm.router import Router
    from hwz_ocr.verify import SCANNED_VENDORS, CachingReader, router_reader

    reader = router_reader(Router.from_env())
    evidence = {}
    for name, (pdf_path, page_number) in injector.golden_sources(golden_dir).items():
        if injector.vendor_of(name) in SCANNED_VENDORS:
            evidence[name] = injector.PageEvidence(
                image_png=render_page_png(pdf_path, page_number), reader=CachingReader(reader)
            )
    return evidence


def run_hack_rate(arguments: argparse.Namespace) -> int:
    pages = injector.load_clean_pages(arguments.golden_dir)
    source_texts = injector.load_source_texts(arguments.golden_dir)
    evidence = {
        name: injector.PageEvidence(layout_text=text) for name, text in source_texts.items()
    }
    if arguments.verify_scanned:
        evidence.update(scanned_page_evidence(arguments.golden_dir))
    skipped = injector.failing_clean_pages(pages, evidence)
    outcomes = injector.run_injections(pages, seed=arguments.seed, evidence=evidence)
    print(injector.format_outcomes(outcomes))
    for name, reason in skipped.items():
        print(f"skipped {name}: {reason}")
    return 0 if injector.catch_rate(outcomes) >= arguments.min_rate else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hwz_ocr")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--downloads-dir", type=Path, default=DOWNLOADS_DIR)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("scan").set_defaults(handler=run_scan)
    process = commands.add_parser("process")
    process.add_argument("--vendor")
    process.add_argument("--sha")
    process.add_argument("--max-pages", type=int)
    process.add_argument(
        "--budget-minutes",
        type=float,
        default=0,
        help="stop starting new pages after this many minutes (0 = no limit)",
    )
    process.add_argument("--no-llm", action="store_true")
    process.add_argument("--retry-quarantined", action="store_true")
    process.add_argument("--after")
    process.set_defaults(handler=run_process)
    commands.add_parser("rollup").set_defaults(handler=run_rollup)
    commands.add_parser("stats").set_defaults(handler=run_stats)
    coverage_parser = commands.add_parser("coverage")
    coverage_parser.add_argument("--baseline", type=Path, default=COVERAGE_BASELINE_PATH)
    coverage_parser.add_argument("--no-drop", action="store_true")
    coverage_parser.add_argument("--update-baseline", action="store_true")
    coverage_parser.set_defaults(handler=run_coverage)
    requalify_parser = commands.add_parser("requalify")
    requalify_parser.add_argument("--vendor")
    requalify_parser.add_argument("--dry-run", action="store_true")
    requalify_parser.add_argument("--demote-failing", action="store_true")
    requalify_parser.set_defaults(handler=run_requalify)
    audit_parser = commands.add_parser("audit")
    audit_parser.add_argument("--vendor")
    audit_parser.set_defaults(handler=run_audit)
    replay_parser = commands.add_parser("replay")
    replay_parser.add_argument("--vendor")
    replay_parser.set_defaults(handler=run_replay)
    hack_rate = commands.add_parser("hack-rate")
    hack_rate.add_argument("--golden-dir", type=Path, default=GOLDEN_DIR)
    hack_rate.add_argument("--seed", type=int, default=injector.DEFAULT_SEED)
    hack_rate.add_argument("--min-rate", type=float, default=injector.TARGET_CATCH_RATE)
    hack_rate.add_argument("--verify-scanned", action="store_true")
    hack_rate.set_defaults(handler=run_hack_rate)
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    return arguments.handler(arguments)
