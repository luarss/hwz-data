import argparse
import csv
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from hwz_ocr.manifest import load_manifest
from hwz_ocr.schema import DOWNLOADS_DIR, MANIFEST_PATH, PRICES_DIR

BASELINE_PATH = Path("coverage_baseline.json")
CAUSE_DUPLICATE_ONLY = "duplicate_only"
CAUSE_UNEXTRACTED = "unextracted"
CAUSE_UNSCANNED = "unscanned"


@dataclass
class CoverageReport:
    downloaded_months: list[str]
    priced_months: list[str]
    missing_months: list[str]
    missing_causes: dict[str, str] = field(default_factory=dict)
    missing_vendor_months: list[tuple[str, str]] = field(default_factory=list)


def downloaded_months(downloads_dir: Path = DOWNLOADS_DIR) -> list[str]:
    if not downloads_dir.exists():
        return []
    return sorted(
        month_dir.name
        for month_dir in downloads_dir.iterdir()
        if month_dir.is_dir() and any(month_dir.glob("*.pdf"))
    )


def has_price_rows(csv_path: Path) -> bool:
    with open(csv_path, newline="") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        return any(row for row in reader)


def priced_vendor_months(prices_dir: Path = PRICES_DIR) -> set[tuple[str, str]]:
    return {
        (csv_path.parent.parent.name, csv_path.parent.name)
        for csv_path in prices_dir.glob("*/*/*.csv")
        if has_price_rows(csv_path)
    }


def downloaded_vendor_months(manifest_path: Path = MANIFEST_PATH) -> set[tuple[str, str]]:
    return {
        (entry.vendor, Path(path).parent.name)
        for entry in load_manifest(manifest_path).values()
        for path in entry.paths
    }


def classify_missing_month(month: str, manifest_path: Path, downloads_dir: Path) -> str:
    month_paths = {str(path) for path in (downloads_dir / month).glob("*.pdf")}
    entries = [
        entry
        for entry in load_manifest(manifest_path).values()
        if month_paths.intersection(entry.paths)
    ]
    known_paths = {path for entry in entries for path in entry.paths}
    if not month_paths <= known_paths:
        return CAUSE_UNSCANNED
    if all(entry.month < month for entry in entries):
        return CAUSE_DUPLICATE_ONLY
    return CAUSE_UNEXTRACTED


def build_report(
    downloads_dir: Path = DOWNLOADS_DIR,
    prices_dir: Path = PRICES_DIR,
    manifest_path: Path = MANIFEST_PATH,
) -> CoverageReport:
    months = downloaded_months(downloads_dir)
    priced = priced_vendor_months(prices_dir)
    priced_months = sorted({month for _, month in priced})
    missing = [month for month in months if month not in priced_months]
    causes = {
        month: classify_missing_month(month, manifest_path, downloads_dir) for month in missing
    }
    missing_vendor_months = sorted(
        (vendor, month)
        for vendor, month in downloaded_vendor_months(manifest_path) - priced
        if month in months
    )
    return CoverageReport(months, priced_months, missing, causes, missing_vendor_months)


def load_baseline(path: Path = BASELINE_PATH) -> set[str]:
    if not path.exists():
        return set()
    return set(json.loads(path.read_text())["known_missing_months"])


def new_gaps(report: CoverageReport, baseline: set[str]) -> list[str]:
    return [month for month in report.missing_months if month not in baseline]


def stale_baseline_entries(report: CoverageReport, baseline: set[str]) -> list[str]:
    return sorted(baseline - set(report.missing_months))


def vendor_gaps_by_month(report: CoverageReport) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for vendor, month in report.missing_vendor_months:
        grouped[month].append(vendor)
    return grouped


def format_report(report: CoverageReport, baseline: set[str]) -> str:
    lines = [
        f"downloaded_months={len(report.downloaded_months)} "
        f"priced_months={len(report.priced_months)} missing_months={len(report.missing_months)}"
    ]
    for month in report.missing_months:
        status = "known" if month in baseline else "NEW"
        lines.append(f"missing {month} cause={report.missing_causes[month]} {status}")
    for month, vendors in sorted(vendor_gaps_by_month(report).items()):
        lines.append(f"vendor_gap {month} {','.join(sorted(vendors))}")
    return "\n".join(lines)


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Check that every downloaded month has prices")
    parser.add_argument("--downloads-dir", type=Path, default=DOWNLOADS_DIR)
    parser.add_argument("--prices-dir", type=Path, default=PRICES_DIR)
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    parser.add_argument("--check", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    report = build_report(arguments.downloads_dir, arguments.prices_dir, arguments.manifest)
    baseline = load_baseline(arguments.baseline)
    print(format_report(report, baseline))
    gaps = new_gaps(report, baseline)
    if arguments.check and gaps:
        print(f"coverage dropped: {', '.join(gaps)} downloaded but absent from data/prices")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
