from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from hwz_ocr.manifest import load_page_states, record_page_status
from hwz_ocr.output import (
    read_records,
    rows_csv_path,
    sha_prefix,
    subdir,
    write_page_rows,
    write_quarantine,
)
from hwz_ocr.qa import (
    check_page,
    count_numeric_tokens,
    only_salvageable_failures,
    without_ungrounded_rows,
)
from hwz_ocr.schema import (
    INTERMEDIATE_DIR,
    QUARANTINE_DIR,
    ManifestEntry,
    PageResult,
    PageStatus,
    PriceRow,
)

OPTIONAL_ROW_FIELDS = ("category", "brand", "variant", "bundle_cpu", "warranty")


@dataclass
class RequalifyReport:
    requalified: Counter = field(default_factory=Counter)
    still_quarantined: Counter = field(default_factory=Counter)
    failing_checks: Counter = field(default_factory=Counter)
    missing_text: Counter = field(default_factory=Counter)
    stale: list[str] = field(default_factory=list)
    orphaned: list[str] = field(default_factory=list)
    accepted_now_failing: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class QuarantinedPage:
    path: Path
    result: PageResult


def page_label(vendor: str, sha256: str, page_number: int) -> str:
    return f"{vendor}/{sha_prefix(sha256)}_p{page_number}"


def layout_text_for(entry: ManifestEntry, page_number: int, data_dir: Path) -> str | None:
    directory = subdir(data_dir, INTERMEDIATE_DIR) / entry.vendor / sha_prefix(entry.sha256)
    path = directory / f"p{page_number}.txt"
    return path.read_text() if path.exists() else None


def quarantined_pages(data_dir: Path, vendor: str | None) -> list[QuarantinedPage]:
    root = subdir(data_dir, QUARANTINE_DIR)
    pattern = f"{vendor}/*.json" if vendor else "*/*.json"
    return [
        QuarantinedPage(path=path, result=PageResult.model_validate_json(path.read_text()))
        for path in sorted(root.glob(pattern))
    ]


def requalified_result(result: PageResult, layout_text: str) -> tuple[PageResult, list[str]]:
    candidate = result.model_copy(
        update={
            "numeric_tokens_in_source": count_numeric_tokens(layout_text),
            "status": PageStatus.DONE,
            "quarantine_reason": None,
        }
    )
    report = check_page(candidate, layout_text, None)
    failures = [check.name for check in report.checks if not check.passed]
    if failures and not only_salvageable_failures(report):
        return candidate, failures
    filtered = without_ungrounded_rows(candidate, layout_text)
    if len(filtered.rows) == len(candidate.rows):
        return filtered, failures
    report = check_page(filtered, layout_text, None)
    failures = [check.name for check in report.checks if not check.passed]
    if failures:
        return candidate, failures
    return filtered, failures


def promote(
    entry: ManifestEntry,
    page: QuarantinedPage,
    result: PageResult,
    data_dir: Path,
    state_path: Path,
) -> None:
    write_page_rows(entry, result, data_dir)
    record_page_status(entry, result.page_number, PageStatus.DONE, state_path)
    page.path.unlink()


def requalify_quarantined(
    manifest: dict[str, ManifestEntry],
    data_dir: Path,
    state_path: Path,
    vendor: str | None,
    dry_run: bool,
    report: RequalifyReport,
) -> None:
    states = load_page_states(state_path)
    for page in quarantined_pages(data_dir, vendor):
        result = page.result
        label = page_label(result.vendor, result.sha256, result.page_number)
        entry = manifest.get(result.sha256)
        if entry is None:
            report.orphaned.append(label)
            continue
        if states.get(result.sha256, {}).get(result.page_number) != PageStatus.QUARANTINED:
            report.stale.append(label)
            continue
        layout_text = layout_text_for(entry, result.page_number, data_dir)
        if layout_text is None:
            report.missing_text[result.vendor] += 1
            continue
        candidate, failures = requalified_result(result, layout_text)
        if failures:
            report.still_quarantined[result.vendor] += 1
            report.failing_checks[tuple(failures)] += 1
            continue
        report.requalified[result.vendor] += 1
        if not dry_run:
            promote(entry, page, candidate, data_dir, state_path)


def record_to_row(record: dict[str, str]) -> PriceRow:
    optional = {name: record.get(name) or None for name in OPTIONAL_ROW_FIELDS}
    return PriceRow(product=record["product"], price_sgd=float(record["price_sgd"]), **optional)


def accepted_results(entry: ManifestEntry, data_dir: Path) -> list[PageResult]:
    grouped: dict[int, list[dict[str, str]]] = defaultdict(list)
    for record in read_records(rows_csv_path(entry, data_dir)):
        grouped[int(record["page_number"])].append(record)
    return [
        PageResult(
            sha256=entry.sha256,
            vendor=entry.vendor,
            page_number=page_number,
            method=records[0]["method"],
            provider=records[0]["provider"] or None,
            model=records[0]["model"] or None,
            rows=[record_to_row(record) for record in records],
        )
        for page_number, records in sorted(grouped.items())
    ]


def demote(
    entry: ManifestEntry,
    result: PageResult,
    failures: list[str],
    data_dir: Path,
    state_path: Path,
) -> None:
    quarantined = result.model_copy(
        update={
            "status": PageStatus.QUARANTINED,
            "quarantine_reason": f"requalify: fails current gates ({'+'.join(failures)})",
        }
    )
    write_quarantine(entry, quarantined, data_dir)
    record_page_status(entry, result.page_number, PageStatus.QUARANTINED, state_path)


def report_accepted(
    manifest: dict[str, ManifestEntry],
    data_dir: Path,
    vendor: str | None,
    report: RequalifyReport,
    demote_state_path: Path | None = None,
) -> None:
    for entry in manifest.values():
        if vendor and entry.vendor != vendor:
            continue
        for result in accepted_results(entry, data_dir):
            layout_text = layout_text_for(entry, result.page_number, data_dir)
            if layout_text is None:
                continue
            _, failures = requalified_result(result, layout_text)
            if failures:
                report.accepted_now_failing.append(
                    page_label(entry.vendor, entry.sha256, result.page_number)
                )
                if demote_state_path is not None:
                    demote(entry, result, failures, data_dir, demote_state_path)


def requalify(
    manifest: dict[str, ManifestEntry],
    data_dir: Path,
    state_path: Path,
    vendor: str | None = None,
    dry_run: bool = False,
    demote_failing: bool = False,
) -> RequalifyReport:
    report = RequalifyReport()
    requalify_quarantined(manifest, data_dir, state_path, vendor, dry_run, report)
    demote_path = state_path if demote_failing and not dry_run else None
    report_accepted(manifest, data_dir, vendor, report, demote_path)
    return report


def quarantine_share(manifest: dict[str, ManifestEntry], vendor: str | None, released: int) -> str:
    entries = [entry for entry in manifest.values() if not vendor or entry.vendor == vendor]
    pages = sum(entry.page_count for entry in entries)
    quarantined = sum(entry.pages_quarantined for entry in entries) - released
    share = quarantined / pages if pages else 0.0
    return f"{quarantined}/{pages} ({share:.1%})"


def format_report(report: RequalifyReport, dry_run: bool, before: str, after: str) -> str:
    vendors = sorted(set(report.requalified) | set(report.still_quarantined))
    lines = [
        f"mode={'dry-run' if dry_run else 'write'}",
        f"requalified={sum(report.requalified.values())} "
        f"still_quarantined={sum(report.still_quarantined.values())} "
        f"missing_text={sum(report.missing_text.values())} stale={len(report.stale)} "
        f"orphaned={len(report.orphaned)}",
    ]
    for name in vendors:
        lines.append(
            f"vendor={name} requalified={report.requalified[name]} "
            f"still_quarantined={report.still_quarantined[name]} "
            f"missing_text={report.missing_text[name]}"
        )
    for checks, count in report.failing_checks.most_common():
        lines.append(f"failing {'+'.join(checks)}={count}")
    lines.extend(f"stale {label}" for label in report.stale)
    lines.extend(f"orphaned {label}" for label in report.orphaned)
    lines.extend(f"accepted_now_failing {label}" for label in report.accepted_now_failing)
    lines.append(f"accepted_now_failing={len(report.accepted_now_failing)}")
    lines.append(f"quarantine_before={before} quarantine_after={after}")
    return "\n".join(lines)
