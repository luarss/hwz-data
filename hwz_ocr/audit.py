"""Offline QA audit of published pages.

Re-runs the page checks on every published page that has stored source text and
reports, per vendor, how many would be quarantined and by which check. No model
calls: use it to see what a change to the QA checks or the grounding gate would
do to the published data before merging it.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from hwz_ocr.manifest import load_manifest
from hwz_ocr.output import read_records, rows_csv_path, sha_prefix
from hwz_ocr.qa import check_page, count_numeric_tokens
from hwz_ocr.schema import ExtractionMethod, PageResult, PriceRow

ROW_FIELDS = ("variant", "bundle_cpu", "brand", "category")


@dataclass
class VendorAudit:
    pages: int = 0
    failing: int = 0
    rows: int = 0
    failures: Counter = field(default_factory=Counter)


def published_pages(data_dir: Path, vendor: str | None = None):
    manifest = load_manifest(data_dir / "manifest.jsonl")
    for sha, entry in manifest.items():
        if vendor and entry.vendor != vendor:
            continue
        path = rows_csv_path(entry, data_dir)
        by_page: dict[int, list[dict]] = defaultdict(list)
        for record in read_records(path):
            by_page[int(record["page_number"])].append(record)
        for page_number, records in sorted(by_page.items()):
            yield entry.vendor, sha, page_number, records


def price_row(record: dict) -> PriceRow | None:
    try:
        extras = {name: record.get(name) or None for name in ROW_FIELDS}
        return PriceRow(product=record["product"], price_sgd=float(record["price_sgd"]), **extras)
    except (KeyError, ValueError):
        return None


def audit(data_dir: Path, vendor: str | None = None) -> dict[str, VendorAudit]:
    results: dict[str, VendorAudit] = defaultdict(VendorAudit)
    for page_vendor, sha, page_number, records in published_pages(data_dir, vendor):
        text_path = (
            data_dir / "intermediate" / page_vendor / sha_prefix(sha) / f"p{page_number}.txt"
        )
        if not text_path.exists():
            continue
        layout = text_path.read_text()
        rows = [row for row in map(price_row, records) if row is not None]
        if not rows:
            continue
        result = PageResult(
            sha256=sha,
            vendor=page_vendor,
            page_number=page_number,
            method=ExtractionMethod.TEXT_LAYER,
            rows=rows,
            numeric_tokens_in_source=count_numeric_tokens(layout),
        )
        report = check_page(result, layout, None)
        failed = [check.name for check in report.checks if not check.passed]
        summary = results[page_vendor]
        summary.pages += 1
        summary.rows += len(rows)
        if failed:
            summary.failing += 1
            summary.failures.update(failed)
    return results


def format_audit(results: dict[str, VendorAudit]) -> str:
    lines = [
        "| vendor | pages | would quarantine | rate | rows | failing checks |",
        "|---|---|---|---|---|---|",
    ]
    for name, summary in sorted(results.items()):
        checks = ", ".join(f"{check} {count}" for check, count in summary.failures.most_common())
        rate = summary.failing / summary.pages if summary.pages else 0
        lines.append(
            f"| {name} | {summary.pages} | {summary.failing} | {rate:.0%} | {summary.rows} | {checks} |"
        )
    total_pages = sum(summary.pages for summary in results.values())
    total_failing = sum(summary.failing for summary in results.values())
    share = total_failing / total_pages if total_pages else 0
    lines.append(
        f"\n{total_failing}/{total_pages} published text pages would be quarantined ({share:.1%})."
    )
    return "\n".join(lines)
