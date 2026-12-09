from pathlib import Path

from hwz_ocr import bakeoff
from hwz_ocr.bakeoff import GoldenPage, MethodOutcome
from hwz_ocr.schema import PriceRow

ROW = PriceRow(product="Widget", price_sgd=100)


def golden(vendor: str, page_number: int = 1) -> GoldenPage:
    return GoldenPage(vendor, Path("x.pdf"), page_number, True, [ROW], [])


def fake_evaluate(page: GoldenPage, providers: list[str]) -> list[MethodOutcome]:
    return [MethodOutcome(page.vendor, provider, [ROW], 1.0) for provider in providers]


def run(monkeypatch, output: Path, pages: list[GoldenPage], *extra: str) -> str:
    monkeypatch.setattr(bakeoff, "load_golden_pages", lambda vendors: pages)
    monkeypatch.setattr(bakeoff, "evaluate_page", fake_evaluate)
    bakeoff.main(["--providers", "gemini", "--output", str(output), *extra])
    return output.read_text()


def test_rerun_replaces_its_own_rows_and_keeps_the_others(tmp_path, monkeypatch):
    output = tmp_path / "bakeoff.md"
    run(monkeypatch, output, [golden("bizgram"), golden("laser")])
    table = run(monkeypatch, output, [golden("laser")])
    assert table.count("| bizgram p1 | gemini |") == 1
    assert table.count("| laser p1 | gemini |") == 1


def test_budget_stops_starting_new_pages_but_keeps_finished_ones(tmp_path, monkeypatch, capsys):
    output = tmp_path / "bakeoff.md"
    clock = iter([0.0, 0.0, 10_000.0, 10_000.0])
    monkeypatch.setattr(bakeoff.time, "monotonic", lambda: next(clock))
    table = run(monkeypatch, output, [golden("bizgram"), golden("laser")], "--budget-minutes", "1")
    assert "bizgram p1" in table
    assert "laser p1" not in table
    assert "not run (time budget reached): laser p1" in capsys.readouterr().out


def test_provider_is_tested_alone_and_fails_fast(monkeypatch):
    class Named:
        def __init__(self, name):
            self.name = name

    monkeypatch.setattr(
        "hwz_ocr.llm.providers.build_providers", lambda: [Named("gemini"), Named("zai")]
    )
    router = bakeoff.build_single_provider_router("gemini")
    assert list(router.providers) == ["gemini"]
    assert router.max_attempts == bakeoff.BAKEOFF_MAX_ATTEMPTS == 2
