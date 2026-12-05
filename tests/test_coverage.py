import json
from datetime import date
from pathlib import Path

from hwz_ocr.coverage import (
    CAUSE_DUPLICATE_ONLY,
    CAUSE_UNEXTRACTED,
    CAUSE_UNSCANNED,
    build_report,
    load_baseline,
    main,
    new_gaps,
    stale_baseline_entries,
)
from hwz_ocr.manifest import save_manifest
from hwz_ocr.schema import ManifestEntry

PRICE_HEADER = "item,price_sgd\n"


def add_download(downloads: Path, month: str, name: str) -> Path:
    path = downloads / month / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF")
    return path


def add_prices(prices: Path, vendor: str, month: str, body: str = "Item A,100\n") -> None:
    path = prices / vendor / month / "abcdef01.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(PRICE_HEADER + body)


def make_entry(sha256: str, month: str, paths: list[Path]) -> ManifestEntry:
    return ManifestEntry(
        sha256=sha256,
        vendor="fuwell",
        month=month,
        paths=[str(path) for path in paths],
        page_count=2,
        has_text_layer=True,
        first_seen=date(2026, 10, 1),
    )


def build_corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    downloads = tmp_path / "downloads"
    prices = tmp_path / "prices"
    manifest = tmp_path / "manifest.jsonl"
    september = add_download(downloads, "2026-09", "fuwell_a.pdf")
    october = add_download(downloads, "2026-10", "fuwell_a.pdf")
    november = add_download(downloads, "2026-11", "fuwell_b.pdf")
    add_prices(prices, "fuwell", "2026-09")
    entries = {
        "a" * 64: make_entry("a" * 64, "2026-09", [september, october]),
        "b" * 64: make_entry("b" * 64, "2026-11", [november]),
    }
    save_manifest(entries, manifest)
    return downloads, prices, manifest


def test_full_coverage_has_no_missing_months(tmp_path):
    downloads, prices, manifest = build_corpus(tmp_path)
    add_prices(prices, "fuwell", "2026-10")
    add_prices(prices, "fuwell", "2026-11")
    report = build_report(downloads, prices, manifest)
    assert report.missing_months == []
    assert report.priced_months == ["2026-09", "2026-10", "2026-11"]


def test_missing_months_are_classified_by_cause(tmp_path):
    downloads, prices, manifest = build_corpus(tmp_path)
    add_download(downloads, "2026-12", "fuwell_c.pdf")
    report = build_report(downloads, prices, manifest)
    assert report.missing_months == ["2026-10", "2026-11", "2026-12"]
    assert report.missing_causes == {
        "2026-10": CAUSE_DUPLICATE_ONLY,
        "2026-11": CAUSE_UNEXTRACTED,
        "2026-12": CAUSE_UNSCANNED,
    }


def test_header_only_price_file_does_not_count(tmp_path):
    downloads, prices, manifest = build_corpus(tmp_path)
    add_prices(prices, "fuwell", "2026-10")
    add_prices(prices, "fuwell", "2026-11", body="")
    report = build_report(downloads, prices, manifest)
    assert report.missing_months == ["2026-11"]


def test_missing_vendor_months_are_reported(tmp_path):
    downloads, prices, manifest = build_corpus(tmp_path)
    report = build_report(downloads, prices, manifest)
    assert report.missing_vendor_months == [("fuwell", "2026-10"), ("fuwell", "2026-11")]


def test_baseline_suppresses_known_gaps_and_flags_stale_entries(tmp_path):
    downloads, prices, manifest = build_corpus(tmp_path)
    add_prices(prices, "fuwell", "2026-11")
    report = build_report(downloads, prices, manifest)
    assert new_gaps(report, {"2026-10"}) == []
    assert new_gaps(report, set()) == ["2026-10"]
    assert stale_baseline_entries(report, {"2026-10", "2026-11"}) == ["2026-11"]


def check_exit_code(tmp_path: Path, baseline_months: list[str]) -> int:
    downloads, prices, manifest = build_corpus(tmp_path)
    add_prices(prices, "fuwell", "2026-11")
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"known_missing_months": baseline_months}))
    return main(
        [
            "--downloads-dir",
            str(downloads),
            "--prices-dir",
            str(prices),
            "--manifest",
            str(manifest),
            "--baseline",
            str(baseline),
            "--check",
        ]
    )


def test_check_fails_when_coverage_drops(tmp_path):
    assert check_exit_code(tmp_path, []) == 1


def test_check_passes_when_every_gap_is_known(tmp_path):
    assert check_exit_code(tmp_path, ["2026-10"]) == 0


def test_every_downloaded_month_has_prices():
    report = build_report()
    baseline = load_baseline()
    assert new_gaps(report, baseline) == [], report.missing_causes
    assert stale_baseline_entries(report, baseline) == []
