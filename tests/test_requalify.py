from datetime import date

import pytest

from hwz_ocr.cli import main
from hwz_ocr.manifest import load_manifest, load_page_states, save_manifest, save_page_states
from hwz_ocr.output import quarantine_path, read_records, rows_csv_path, write_page_rows
from hwz_ocr.requalify import requalify
from hwz_ocr.schema import (
    ExtractionMethod,
    ManifestEntry,
    PageResult,
    PageStatus,
    PriceRow,
)

SHA256 = "ab" * 32
PRODUCTS = [f"TP-Link Archer Model {chr(65 + index)}" for index in range(24)]


def leader_text(products: list[str]) -> str:
    return "\n".join(f"{name} ..............{100 + index}" for index, name in enumerate(products))


def page_result(page_number: int, products: list[str], status: PageStatus) -> PageResult:
    return PageResult(
        sha256=SHA256,
        vendor="bizgram",
        page_number=page_number,
        method=ExtractionMethod.TEXT_LAYER_LLM,
        provider="fake",
        model="fake-model",
        rows=[PriceRow(product=name, price_sgd=100 + index) for index, name in enumerate(products)],
        numeric_tokens_in_source=0,
        status=status,
        quarantine_reason="row_count_plausible: 24 rows, limit 5"
        if status == PageStatus.QUARANTINED
        else None,
    )


def write_text(data_dir, page_number: int, text: str) -> None:
    directory = data_dir / "intermediate" / "bizgram" / SHA256[:8]
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"p{page_number}.txt").write_text(text)


def write_quarantined(data_dir, entry: ManifestEntry, result: PageResult) -> None:
    path = quarantine_path(entry, result.page_number, data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.model_dump_json(indent=2))


@pytest.fixture
def workspace(tmp_path):
    data_dir = tmp_path / "data"
    entry = ManifestEntry(
        sha256=SHA256,
        vendor="bizgram",
        month="2026-09",
        paths=["downloads/2026-09/bizgram.pdf"],
        page_count=4,
        has_text_layer=True,
        first_seen=date(2026, 9, 1),
        pages_done=2,
        pages_quarantined=2,
        completed=True,
    )
    recoverable = page_result(1, PRODUCTS, PageStatus.QUARANTINED)
    incomplete = page_result(2, PRODUCTS[:6], PageStatus.QUARANTINED)
    stale = page_result(3, PRODUCTS, PageStatus.QUARANTINED)
    accepted_incomplete = page_result(4, PRODUCTS[:6], PageStatus.DONE)
    for result in (recoverable, incomplete, stale):
        write_quarantined(data_dir, entry, result)
    write_page_rows(entry, page_result(3, PRODUCTS, PageStatus.DONE), data_dir)
    write_page_rows(entry, accepted_incomplete, data_dir)
    for page_number in range(1, 5):
        write_text(data_dir, page_number, leader_text(PRODUCTS))
    save_manifest({SHA256: entry}, data_dir / "manifest.jsonl")
    states = {
        SHA256: {
            1: PageStatus.QUARANTINED,
            2: PageStatus.QUARANTINED,
            3: PageStatus.DONE,
            4: PageStatus.DONE,
        }
    }
    save_page_states(states, data_dir / "page_state.jsonl")
    return data_dir, entry


def run(data_dir, dry_run: bool):
    manifest = load_manifest(data_dir / "manifest.jsonl")
    report = requalify(manifest, data_dir, data_dir / "page_state.jsonl", dry_run=dry_run)
    return manifest, report


def test_dry_run_reports_without_writing(workspace):
    data_dir, entry = workspace
    before = sorted(path.read_bytes() for path in data_dir.rglob("*") if path.is_file())

    _, report = run(data_dir, dry_run=True)

    assert report.requalified["bizgram"] == 1
    assert report.still_quarantined["bizgram"] == 1
    assert report.stale == [f"bizgram/{SHA256[:8]}_p3"]
    assert report.accepted_now_failing == [f"bizgram/{SHA256[:8]}_p4"]
    after = sorted(path.read_bytes() for path in data_dir.rglob("*") if path.is_file())
    assert before == after


def test_write_promotes_recovered_page_only(workspace):
    data_dir, entry = workspace

    manifest, report = run(data_dir, dry_run=False)

    assert report.requalified["bizgram"] == 1
    assert not quarantine_path(entry, 1, data_dir).exists()
    assert quarantine_path(entry, 2, data_dir).exists()
    assert quarantine_path(entry, 3, data_dir).exists()
    pages = {int(record["page_number"]) for record in read_records(rows_csv_path(entry, data_dir))}
    assert pages == {1, 3, 4}
    states = load_page_states(data_dir / "page_state.jsonl")[SHA256]
    assert states == {
        1: PageStatus.DONE,
        2: PageStatus.QUARANTINED,
        3: PageStatus.DONE,
        4: PageStatus.DONE,
    }
    assert manifest[SHA256].pages_done == 3
    assert manifest[SHA256].pages_quarantined == 1


def test_cli_dry_run_prints_quarantine_shares(workspace, capsys):
    data_dir, _ = workspace

    assert main(["--data-dir", str(data_dir), "requalify", "--dry-run"]) == 0

    output = capsys.readouterr().out
    assert "requalified=1 still_quarantined=1 missing_text=0 stale=1 orphaned=0" in output
    assert "accepted_now_failing=1" in output
    assert output.rstrip().endswith("quarantine_before=2/4 (50.0%) quarantine_after=1/4 (25.0%)")
    assert load_manifest(data_dir / "manifest.jsonl")[SHA256].pages_quarantined == 2


def test_cli_write_saves_manifest_counters(workspace, capsys):
    data_dir, _ = workspace

    assert main(["--data-dir", str(data_dir), "requalify", "--vendor", "bizgram"]) == 0

    assert "quarantine_before=2/4 (50.0%) quarantine_after=1/4 (25.0%)" in capsys.readouterr().out
    assert load_manifest(data_dir / "manifest.jsonl")[SHA256].pages_quarantined == 1


def test_demote_failing_moves_accepted_page_to_quarantine(workspace):
    data_dir, entry = workspace
    manifest = load_manifest(data_dir / "manifest.jsonl")

    report = requalify(manifest, data_dir, data_dir / "page_state.jsonl", demote_failing=True)

    assert report.accepted_now_failing == [f"bizgram/{SHA256[:8]}_p4"]
    assert quarantine_path(entry, 4, data_dir).exists()
    pages = {int(record["page_number"]) for record in read_records(rows_csv_path(entry, data_dir))}
    assert 4 not in pages
    states = load_page_states(data_dir / "page_state.jsonl")[SHA256]
    assert states[4] == PageStatus.QUARANTINED
    assert "requalify" in quarantine_path(entry, 4, data_dir).read_text()


def test_demote_failing_is_inert_on_dry_run(workspace):
    data_dir, entry = workspace

    manifest = load_manifest(data_dir / "manifest.jsonl")
    requalify(manifest, data_dir, data_dir / "page_state.jsonl", dry_run=True, demote_failing=True)

    assert not quarantine_path(entry, 4, data_dir).exists()
