import json
import shutil
from pathlib import Path

import pdfplumber
import pytest

from hwz_ocr.cli import main
from hwz_ocr.manifest import load_manifest
from hwz_ocr.parsers.dynacore import (
    PriceColumn,
    flow_layout,
    list_row,
    parse_page,
    parse_words,
    split_overlapping_chars,
    stream_runs,
)
from hwz_ocr.qa import check_page, count_numeric_tokens, restrict_to_golden_products, row_f1
from hwz_ocr.schema import ExtractionMethod, PageResult, PriceRow, QaCheck, QaReport

GOLDEN_DIR = Path(__file__).parent / "golden"
SAMPLE_PDF = Path("downloads/2026-09/dynacore_15tdWCJ_A5cRM49RAUlx7ea_7cZD1704W.pdf")
SPLICED_PDF = Path("downloads/2025-08/pc_themes_1Zbmah9zF6NFZS0jf5YrJnbQ_-m4Iijiz.pdf")
FONT_SIZE = 4.8
CHAR_WIDTH = 3.0


def make_word(text: str, x0: float, top: float, order: int) -> dict:
    return {
        "text": text,
        "x0": x0,
        "x1": x0 + CHAR_WIDTH * len(text),
        "top": top,
        "bottom": top + FONT_SIZE,
        "size": FONT_SIZE,
        "order": order,
    }


def words_from_rows(rows: list[list[tuple[str, float]]], line_height: float = 8.0) -> list[dict]:
    words = []
    for line_number, row in enumerate(rows):
        for text, x0 in row:
            words.append(make_word(text, x0, line_number * line_height, len(words)))
    return words


def golden_rows(name: str) -> tuple[dict, list[PriceRow]]:
    payload = json.loads((GOLDEN_DIR / f"{name}.json").read_text())
    rows = [PriceRow.model_validate(row) for row in payload["rows"] if not row.get("uncertain")]
    return payload, rows


@pytest.fixture(scope="module")
def sample_page_two():
    with pdfplumber.open(SAMPLE_PDF) as pdf:
        page = pdf.pages[1]
        return parse_page(page), flow_layout(page)


def test_golden_matrix_page_is_fully_recovered(sample_page_two):
    rows, _ = sample_page_two
    _, golden = golden_rows("dynacore_p2")
    predicted = restrict_to_golden_products(rows, golden)
    assert row_f1(predicted, golden) == (1.0, 1.0, 1.0)


def test_golden_matrix_page_passes_qa(sample_page_two):
    rows, layout = sample_page_two
    result = PageResult(
        sha256="sample",
        vendor="dynacore",
        page_number=2,
        method=ExtractionMethod.TEXT_LAYER,
        rows=rows,
        numeric_tokens_in_source=count_numeric_tokens(layout),
    )
    assert check_page(result, layout, None).passed


def test_matrix_cells_take_cpu_from_column_header(sample_page_two):
    rows, _ = sample_page_two
    cell = next(
        row
        for row in rows
        if row.product == "ASUS PRIME Z890-P WIFI7-CSM" and row.bundle_cpu == "U5 250K PLUS"
    )
    assert cell.price_sgd == 637


def test_flow_layout_keeps_spliced_price_out_of_product_name():
    with pdfplumber.open(SPLICED_PDF) as pdf:
        layout = flow_layout(pdf.pages[3])
    assert "Lenovo L27i-40 1080P 100Hz Speaker Ips Monitor  145" in layout
    assert "M4o5nitor" not in layout


def test_split_overlapping_chars_separates_price_drawn_over_name():
    chars = [
        {"text": "r", "x0": 128.75, "x1": 131.14, "top": 1, "bottom": 5, "size": FONT_SIZE},
        {"text": "3", "x0": 129.84, "x1": 133.25, "top": 1, "bottom": 5, "size": FONT_SIZE},
        {"text": "3", "x0": 133.2, "x1": 136.61, "top": 1, "bottom": 5, "size": FONT_SIZE},
    ]
    pieces = split_overlapping_chars({"chars": chars})
    assert [piece["text"] for piece in pieces] == ["r", "33"]


def test_stream_runs_order_columns_left_to_right():
    line = [
        make_word("U5", 334.9, 0, 0),
        make_word("225", 341.3, 0, 1),
        make_word("U5", 312.4, 0, 2),
        make_word("225F", 318.7, 0, 3),
    ]
    runs = stream_runs(line)
    assert [[word["text"] for word in run] for run in runs] == [["U5", "225F"], ["U5", "225"]]


def matrix_words() -> list[dict]:
    return words_from_rows(
        [
            [("U5", 100), ("225F", 108), ("U7", 130), ("265K", 138), ("U9", 160), ("285", 168)]
            + [("R7", 190), ("9700X", 198)],
            [("MOTHER", 60), ("ALONE", 80)],
            [("ASUS", 0), ("PRIME", 15), ("Z890-P", 33), ("OFFER", 60)]
            + [("509", 104), ("753", 134), ("1147", 162), ("610", 194), ("99", 240)],
            [("MSI", 0), ("Z890", 12), ("WIFI", 27), ("7", 41), ("420", 70)]
            + [("520", 104), ("760", 134), ("1150", 162), ("620", 194)],
            [("MSI", 0), ("B860", 12), ("PRO", 27), ("OFFER", 60)]
            + [("400", 104), ("640", 134), ("1030", 162), ("500", 194)],
        ]
    )


def test_matrix_rows_map_prices_to_cpu_columns():
    rows = parse_words(matrix_words())
    bundles = {(row.product, row.bundle_cpu): row.price_sgd for row in rows if row.bundle_cpu}
    assert bundles[("ASUS PRIME Z890-P", "U5 225F")] == 509
    assert bundles[("ASUS PRIME Z890-P", "U9 285")] == 1147
    assert bundles[("MSI Z890 WIFI 7", "U7 265K")] == 760


def test_matrix_board_alone_price_becomes_board_row():
    rows = parse_words(matrix_words())
    boards = [row for row in rows if row.bundle_cpu is None and row.product == "MSI Z890 WIFI 7"]
    assert [(row.category, row.price_sgd) for row in boards] == [("Motherboard", 420)]


def test_matrix_ignores_value_outside_its_columns():
    rows = parse_words(matrix_words())
    assert 99 not in [row.price_sgd for row in rows]


def list_words() -> list[dict]:
    return words_from_rows(
        [
            [("ROUTERS", 0), ("PRICE", 60), ("SWITCHES", 90), ("PRICE", 150)],
            [("Archer", 0), ("AX10", 21), ("Router", 36), ("73", 63), ("TL-SF1008D", 90)]
            + [("Switch", 123), ("15", 153)],
            [("Archer", 0), ("AX90", 21), ("OFFER", 60), ("TL-SG105", 90), ("S", 130)]
            + [("24", 153)],
            [("Leadtek", 0), ("RTX", 24), ("2000", 36), ("ADA", 51), ("1329", 60)],
        ]
    )


def test_list_rows_take_price_from_price_column():
    rows = parse_words(list_words())
    assert [(row.category, row.product, row.price_sgd) for row in rows] == [
        ("ROUTERS", "Archer AX10 Router", 73),
        ("SWITCHES", "TL-SF1008D Switch", 15),
        ("SWITCHES", "TL-SG105", 24),
        ("ROUTERS", "Leadtek RTX 2000 ADA", 1329),
    ]


def test_list_skips_placeholder_prices():
    rows = parse_words(list_words())
    assert all("AX90" not in row.product for row in rows)


def test_page_without_price_columns_yields_no_rows():
    words = words_from_rows([[("SRP", 0), ("S$269", 20), ("S$229", 50)]])
    assert parse_words(words) == []


def test_list_splits_price_glued_to_name_inside_price_column():
    words = words_from_rows(
        [
            [("SOFTWARE", 0), ("PRICE", 60)],
            [("Office", 0), ("Medialess168", 30)],
        ]
    )
    rows = parse_words(words)
    assert [(row.product, row.price_sgd) for row in rows] == [("Office Medialess", 168)]


def test_list_category_falls_back_to_text_after_price_header():
    words = words_from_rows(
        [
            [("PRICE", 60), ("MOUSEPADS", 80)],
            [("Tecware", 0), ("Haste", 24), ("Pad", 42), ("19", 63)],
        ]
    )
    rows = parse_words(words)
    assert [(row.category, row.product) for row in rows] == [("MOUSEPADS", "Tecware Haste Pad")]


def test_capacity_matrix_maps_prices_to_variants():
    words = words_from_rows(
        [
            [("500", 100), ("1TB", 130), ("2TB", 160), ("4TB", 190)],
            [("Adata", 0), ("Legend", 18), ("900", 38), ("-", 102), ("299", 130)]
            + [("499", 160), ("699", 190)],
            [("Crucial", 0), ("P310", 24), ("165", 100), ("259", 130)]
            + [("459", 160), ("869", 190)],
        ]
    )
    rows = parse_words(words)
    assert [(row.product, row.variant, row.price_sgd) for row in rows] == [
        ("Adata Legend 900", "1TB", 299),
        ("Adata Legend 900", "2TB", 499),
        ("Adata Legend 900", "4TB", 699),
        ("Crucial P310", "500", 165),
        ("Crucial P310", "1TB", 259),
        ("Crucial P310", "2TB", 459),
        ("Crucial P310", "4TB", 869),
    ]


def test_rows_printed_twice_on_a_page_are_kept_once():
    words = words_from_rows(
        [
            [("PADS", 0), ("PRICE", 60)],
            [("Tecware", 0), ("Haste", 24), ("Pad", 42), ("19", 63)],
            [("Tecware", 0), ("Haste", 24), ("Pad", 42), ("19", 63)],
        ]
    )
    assert len(parse_words(words)) == 1


@pytest.fixture
def dynacore_workspace(tmp_path):
    downloads = tmp_path / "downloads"
    (downloads / "2026-09").mkdir(parents=True)
    shutil.copy(SAMPLE_PDF, downloads / "2026-09" / SAMPLE_PDF.name)
    data_dir = tmp_path / "data"
    common = ["--data-dir", str(data_dir), "--downloads-dir", str(downloads)]
    assert main([*common, "scan"]) == 0
    return data_dir, common


def test_process_without_llm_uses_dynacore_parser(dynacore_workspace, monkeypatch):
    data_dir, common = dynacore_workspace
    parsed = [PriceRow(product="ASUS PRIME Z890-P WIFI7-CSM", bundle_cpu="U5 225F", price_sgd=509)]
    calls = []

    def fake_parse(pdf_path, page_number):
        calls.append(page_number)
        return parsed

    monkeypatch.setattr("hwz_ocr.parsers.dynacore.parse_pdf_page", fake_parse)
    monkeypatch.setattr("hwz_ocr.qa.check_page", passing_report)

    assert main([*common, "process", "--vendor", "dynacore", "--no-llm", "--max-pages", "1"]) == 0

    entry = next(iter(load_manifest(data_dir / "manifest.jsonl").values()))
    rows_path = data_dir / "rows" / "dynacore" / "2026-09" / f"{entry.sha256[:8]}.csv"
    assert calls
    assert "U5 225F" in rows_path.read_text()


def passing_report(result, layout_text, image_png):
    check = QaCheck(name="fake", passed=True)
    return QaReport(sha256=result.sha256, page_number=result.page_number, checks=[check])


def test_price_outside_any_column_does_not_join_next_name():
    words = words_from_rows(
        [
            [("MICE", 120), ("PRICE", 200)],
            [("Bracket", 0), ("$", 60), ("18", 66), ("Mouse", 120), ("$", 190), ("24", 200)],
        ]
    )
    rows = parse_words(words)
    assert [(row.product, row.price_sgd) for row in rows] == [("Mouse", 24)]


def test_spec_line_is_not_taken_as_a_product_name():
    column = PriceColumn(0, 200.0, 240.0, "Power Supplies")
    spec = [make_word("Antenna:", 10, 0, 0), make_word("External", 37, 0, 1)]
    product = [make_word("Strider", 10, 0, 0), make_word("550W", 34, 0, 1)]
    assert list_row(spec, 59.0, column) is None
    assert list_row(product, 59.0, column).product == "Strider 550W"
