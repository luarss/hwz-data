from pathlib import Path

from hwz_ocr import coverage
from hwz_ocr.cli import main


def add_download(downloads_dir: Path, month: str) -> None:
    month_dir = downloads_dir / month
    month_dir.mkdir(parents=True, exist_ok=True)
    (month_dir / "laser_abc.pdf").write_bytes(b"%PDF")


def add_prices(prices_dir: Path, month: str, rows: int = 1, vendor: str = "laser") -> None:
    month_dir = prices_dir / vendor / month
    month_dir.mkdir(parents=True, exist_ok=True)
    body = "".join(f"Item {index},{index + 10}\n" for index in range(rows))
    (month_dir / "abcd1234.csv").write_text("item,price_sgd\n" + body)


def make_tree(tmp_path: Path) -> tuple[Path, Path]:
    downloads_dir = tmp_path / "downloads"
    data_dir = tmp_path / "data"
    for month in ("2026-01", "2026-02", "2026-03"):
        add_download(downloads_dir, month)
    add_prices(data_dir / "prices", "2026-01")
    add_prices(data_dir / "prices", "2026-02", vendor="fuwell")
    return downloads_dir, data_dir


def test_report_lists_downloaded_months_without_prices(tmp_path):
    downloads_dir, data_dir = make_tree(tmp_path)
    report = coverage.build_report(downloads_dir, data_dir / "prices")
    assert report.missing == ["2026-03"]


def test_header_only_csv_does_not_cover_a_month(tmp_path):
    downloads_dir, data_dir = make_tree(tmp_path)
    add_prices(data_dir / "prices", "2026-03", rows=0)
    report = coverage.build_report(downloads_dir, data_dir / "prices")
    assert report.missing == ["2026-03"]


def test_month_without_pdfs_is_not_downloaded(tmp_path):
    downloads_dir, data_dir = make_tree(tmp_path)
    (downloads_dir / "2026-04").mkdir()
    (downloads_dir / "notes").mkdir()
    report = coverage.build_report(downloads_dir, data_dir / "prices")
    assert report.downloaded == {"2026-01", "2026-02", "2026-03"}


def test_full_coverage_has_nothing_missing(tmp_path):
    downloads_dir, data_dir = make_tree(tmp_path)
    add_prices(data_dir / "prices", "2026-03")
    report = coverage.build_report(downloads_dir, data_dir / "prices")
    assert report.missing == []


def test_dropped_months_compares_against_baseline(tmp_path):
    downloads_dir, data_dir = make_tree(tmp_path)
    report = coverage.build_report(downloads_dir, data_dir / "prices")
    assert coverage.dropped_months(report, {"2026-01", "2026-02"}) == []
    assert coverage.dropped_months(report, {"2026-01", "2026-03"}) == ["2026-03"]


def run_cli(tmp_path: Path, *extra: str) -> int:
    downloads_dir = tmp_path / "downloads"
    data_dir = tmp_path / "data"
    return main(
        ["--data-dir", str(data_dir), "--downloads-dir", str(downloads_dir), "coverage", *extra]
    )


def test_cli_strict_check_fails_on_missing_month(tmp_path):
    make_tree(tmp_path)
    assert run_cli(tmp_path) == 1


def test_cli_strict_check_passes_with_full_coverage(tmp_path):
    _, data_dir = make_tree(tmp_path)
    add_prices(data_dir / "prices", "2026-03")
    assert run_cli(tmp_path) == 0


def test_cli_no_drop_gate_follows_baseline(tmp_path):
    _, data_dir = make_tree(tmp_path)
    baseline = tmp_path / "baseline.json"
    assert run_cli(tmp_path, "--baseline", str(baseline), "--update-baseline") == 0
    assert coverage.load_baseline(baseline) == {"2026-01", "2026-02"}
    assert run_cli(tmp_path, "--baseline", str(baseline), "--no-drop") == 0
    for path in (data_dir / "prices" / "fuwell" / "2026-02").glob("*.csv"):
        path.unlink()
    assert run_cli(tmp_path, "--baseline", str(baseline), "--no-drop") == 1


def test_update_baseline_never_shrinks(tmp_path):
    make_tree(tmp_path)
    baseline = tmp_path / "baseline.json"
    coverage.save_baseline(baseline, {"2025-12"})
    run_cli(tmp_path, "--baseline", str(baseline), "--update-baseline")
    assert coverage.load_baseline(baseline) == {"2025-12", "2026-01", "2026-02"}
