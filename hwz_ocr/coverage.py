import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path

from hwz_ocr.schema import ManifestEntry

MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


@dataclass(frozen=True)
class CoverageReport:
    downloaded: frozenset[str]
    covered: frozenset[str]
    carried_over: frozenset[str] = frozenset()

    @property
    def missing(self) -> list[str]:
        return sorted(self.downloaded - self.covered - self.carried_over)


def is_month_dir(path: Path) -> bool:
    return path.is_dir() and MONTH_PATTERN.match(path.name) is not None


def downloaded_months(downloads_dir: Path) -> set[str]:
    if not downloads_dir.is_dir():
        return set()
    return {
        path.name
        for path in downloads_dir.iterdir()
        if is_month_dir(path) and any(path.glob("*.pdf"))
    }


def csv_has_rows(path: Path) -> bool:
    with path.open(newline="") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        return any(row for row in reader)


def covered_months(prices_dir: Path) -> set[str]:
    if not prices_dir.is_dir():
        return set()
    months = set()
    for vendor_dir in prices_dir.iterdir():
        if not vendor_dir.is_dir():
            continue
        for month_dir in vendor_dir.iterdir():
            if is_month_dir(month_dir) and any(
                csv_has_rows(path) for path in month_dir.glob("*.csv")
            ):
                months.add(month_dir.name)
    return months


def download_key(path: Path) -> str:
    return f"{path.parent.name}/{path.name}"


def attributed_months(manifest: dict[str, ManifestEntry]) -> dict[str, str]:
    return {
        download_key(Path(path)): entry.month for entry in manifest.values() for path in entry.paths
    }


def is_carried_over(month_dir: Path, attributed: dict[str, str]) -> bool:
    pdfs = list(month_dir.glob("*.pdf"))
    return bool(pdfs) and all(
        attributed.get(download_key(pdf), month_dir.name) < month_dir.name for pdf in pdfs
    )


def carried_over_months(downloads_dir: Path, manifest: dict[str, ManifestEntry]) -> set[str]:
    attributed = attributed_months(manifest)
    return {
        month
        for month in downloaded_months(downloads_dir)
        if is_carried_over(downloads_dir / month, attributed)
    }


def build_report(
    downloads_dir: Path,
    prices_dir: Path,
    manifest: dict[str, ManifestEntry] | None = None,
) -> CoverageReport:
    covered = covered_months(prices_dir)
    carried_over = carried_over_months(downloads_dir, manifest or {}) - covered
    return CoverageReport(
        downloaded=frozenset(downloaded_months(downloads_dir)),
        covered=frozenset(covered),
        carried_over=frozenset(carried_over),
    )


def load_baseline(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return set(json.loads(path.read_text())["covered_months"])


def save_baseline(path: Path, months: set[str]) -> None:
    payload = {"covered_months": sorted(months)}
    path.write_text(json.dumps(payload, indent=2) + "\n")


def dropped_months(report: CoverageReport, baseline: set[str]) -> list[str]:
    return sorted(baseline - report.covered)


def format_report(report: CoverageReport) -> str:
    lines = [
        f"downloaded_months={len(report.downloaded)} covered_months={len(report.covered)} "
        f"carried_over={len(report.carried_over)} missing={len(report.missing)}"
    ]
    lines.extend(f"carried_over {month}" for month in sorted(report.carried_over))
    lines.extend(f"missing {month}" for month in report.missing)
    return "\n".join(lines)
