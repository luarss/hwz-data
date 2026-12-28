import json
from pathlib import Path

import pytest

from hwz_ocr.grid import BOARD_CATEGORY, BUNDLE_CATEGORY
from hwz_ocr.parsers.techdeals import (
    Anchor,
    Cell,
    Line,
    cells_from_chars,
    group_lines,
    is_card_layout,
    parse_cells,
    parse_page,
    split_glued_label,
    stacked_title,
)
from hwz_ocr.qa import row_f1
from hwz_ocr.schema import PriceRow

ROOT = Path(__file__).parent.parent
GOLDEN_DIR = ROOT / "tests" / "golden"
CHAR_WIDTH = 3.0
CELL_HEIGHT = 6.0
MIN_GOLDEN_F1 = 0.95


def cell(text: str, x0: float, top: float, x1: float | None = None) -> Cell:
    right = x1 if x1 is not None else x0 + CHAR_WIDTH * len(text)
    return Cell(text=text, x0=x0, x1=right, top=top, bottom=top + CELL_HEIGHT)


def char(text: str, x0: float, top: float = 100.0, size: float = 6.0) -> dict:
    return {
        "text": text,
        "x0": x0,
        "x1": x0 + CHAR_WIDTH,
        "top": top,
        "bottom": top + size,
        "size": size,
    }


def word_chars(text: str, x0: float, top: float = 100.0, size: float = 6.0) -> list[dict]:
    return [char(letter, x0 + index * CHAR_WIDTH, top, size) for index, letter in enumerate(text)]


def keys(rows: list[PriceRow]) -> set[tuple]:
    return {(row.product, row.variant, row.bundle_cpu, row.price_sgd) for row in rows}


def test_cells_split_on_gap_size_change_and_backward_jump():
    chars = (
        word_chars("AB C", 10)
        + word_chars("199", 50)
        + word_chars("PROMO", 59, size=5.5)
        + word_chars("12", 70)
    )
    assert [found.text for found in cells_from_chars(chars)] == ["AB C", "199", "PROMO", "12"]


def test_cell_text_keeps_spaces_written_as_characters():
    cells = cells_from_chars(word_chars("RM850x 850w PSU", 10))
    assert [found.text for found in cells] == ["RM850x 850w PSU"]


def test_glued_cpu_labels_split_by_character_position():
    glued = Cell(
        text="14600KF14600K",
        x0=0.0,
        x1=39.0,
        top=0.0,
        bottom=6.0,
        char_starts=tuple(float(index * 3) for index in range(13)),
    )
    pieces = split_glued_label(glued)
    assert [piece.text for piece in pieces] == ["14600KF", "14600K"]
    assert pieces[1].x0 == 21.0


def grid_cells() -> list[Cell]:
    return [
        cell("INTEL ALDER LAKE", 10, 90),
        cell("i3", 102, 90, 108),
        cell("i5", 122, 90, 128),
        cell("i5", 142, 90, 148),
        cell("ASROCK", 10, 100),
        cell("CPU>", 80, 100, 92),
        cell("12100", 98, 100, 112),
        cell("12400F", 117, 100, 133),
        cell("14400", 138, 100, 152),
        cell("upto GHz >", 40, 108),
        cell("4.3", 100, 108, 110),
        cell("4.4", 120, 108, 130),
        cell("H610M-H2/M.2", 10, 116),
        cell("131", 81, 116, 91),
        cell("281", 100, 116, 110),
        cell("286", 120, 116, 130),
        cell("292", 140, 116, 150),
    ]


def test_grid_rows_carry_bundle_cpu_and_board_alone_price():
    rows = parse_cells(grid_cells())
    assert keys(rows) == {
        ("H610M-H2/M.2", None, None, 131),
        ("H610M-H2/M.2", None, "i3 12100", 281),
        ("H610M-H2/M.2", None, "i5 12400F", 286),
        ("H610M-H2/M.2", None, "i5 14400", 292),
    }
    categories = {row.bundle_cpu: row.category for row in rows}
    assert categories[None] == BOARD_CATEGORY
    assert categories["i3 12100"] == BUNDLE_CATEGORY
    assert {row.brand for row in rows} == {"ASROCK"}


def test_capacity_columns_become_variants_and_placeholders_are_skipped():
    cells = [
        cell("SINGLE STICK RAM", 10, 100),
        cell("8GB", 80, 100, 90),
        cell("16GB", 95, 100, 107),
        cell("ADATA 5600MHz CL46", 10, 110),
        cell("-", 84, 110, 86),
        cell("320", 96, 110, 106),
        cell("Kingston 5600MHz", 10, 120),
        cell("185", 80, 120, 90),
        cell("Ask", 96, 120, 106),
    ]
    rows = parse_cells(cells)
    assert keys(rows) == {
        ("ADATA 5600MHz CL46", "16GB", None, 320),
        ("Kingston 5600MHz", "8GB", None, 185),
    }
    assert {row.category for row in rows} == {"SINGLE STICK RAM"}


def test_price_column_list_skips_promo_tags_and_phone_numbers():
    cells = [
        cell("+65-8115", 10, 80),
        cell("0505", 60, 80),
        cell("MONITOR", 10, 100),
        cell("PRICE", 130, 100, 144),
        cell("V247 23.8in FullHD Monitor", 10, 110),
        cell("PROMO", 110, 110, 128),
        cell("119", 133, 110, 143),
        cell("PG27UCDM ROG Swift OLED", 10, 120),
        cell("1,548", 130, 120, 143),
    ]
    rows = parse_cells(cells)
    assert keys(rows) == {
        ("V247 23.8in FullHD Monitor", None, None, 119),
        ("PG27UCDM ROG Swift OLED", None, None, 1548),
    }


def card_cells() -> list[Cell]:
    return [
        cell("CPU COOLER", 150, 20),
        cell("FREEZER III PRO 240", 198, 100, 283),
        cell("AQUA ELITE V3 ARGB", 318, 100, 403),
        cell("BLACK", 208, 115, 235),
        cell("$", 243, 115, 255),
        cell("120.00", 253, 115, 284),
        cell("240", 339, 115, 355),
        cell("$", 363, 115, 381),
        cell("68.00", 379, 115, 404),
        cell("360", 339, 130, 355),
        cell("$", 363, 130, 381),
        cell("85.00", 379, 130, 404),
        cell("FREEZER III PRO 240 ARGB", 192, 160, 288),
        cell("BLACK", 201, 175, 229),
        cell("$", 243, 183, 255),
        cell("133.00", 253, 183, 284),
        cell("WHITE", 202, 190, 228),
        cell("TIMBER M", 320, 160, 400),
        cell("BLACK", 330, 175, 355),
        cell("-", 380, 175, 382),
        cell("WHITE", 330, 190, 355),
        cell("$", 363, 190, 381),
        cell("59.00", 379, 190, 404),
    ]


def test_card_layout_is_detected_by_dollar_anchors():
    assert is_card_layout(group_lines(card_cells()))
    assert not is_card_layout(group_lines(grid_cells()))


def test_card_rows_take_title_above_and_label_beside():
    rows = parse_cells(card_cells())
    assert keys(rows) == {
        ("FREEZER III PRO 240", "BLACK", None, 120),
        ("AQUA ELITE V3 ARGB", "240", None, 68),
        ("AQUA ELITE V3 ARGB", "360", None, 85),
        ("FREEZER III PRO 240 ARGB", "BLACK", None, 133),
        ("FREEZER III PRO 240 ARGB", "WHITE", None, 133),
        ("TIMBER M", "WHITE", None, 59),
    }


def test_inline_offers_on_card_pages_become_rows():
    cells = card_cells() + [cell("*** Separate buy : Windows 11 home @ $165 ***", 100, 300)]
    rows = parse_cells(cells)
    assert ("Windows 11 home", None, None, 165) in keys(rows)


def test_item_uses_nearest_block_header_and_inline_capacity_label():
    def row_cells(texts: list[str], top: float) -> list[Cell]:
        name = cell(texts[0], 19, top, 80)
        return [name] + [cell(text, 80 + 16 * index, top, 90 + 16 * index) for index, text in enumerate(texts[1:])]

    cells = (
        row_cells(["MSI", "CPU>", "7500F", "7600", "7600X"], 100)
        + row_cells(["B650M GAMING", "400", "430", "460", "480"], 107)
        + row_cells(["Value Single Stick RAM", "8GB", "16GB", "32GB"], 200)
        + row_cells(["Crucial 4800MHz", "35", "65", "125", "64GB"], 207)
        + row_cells(["Crucial 5600MHz", "36", "68", "129", "265"], 214)
    )
    rows = [row for row in parse_cells(cells) if row.product.startswith("Crucial")]
    assert {(row.product, row.variant, row.bundle_cpu, row.price_sgd) for row in rows} == {
        ("Crucial 4800MHz", "8GB", None, 35),
        ("Crucial 4800MHz", "16GB", None, 65),
        ("Crucial 4800MHz", "32GB", None, 125),
        ("Crucial 5600MHz", "8GB", None, 36),
        ("Crucial 5600MHz", "16GB", None, 68),
        ("Crucial 5600MHz", "32GB", None, 129),
        ("Crucial 5600MHz", "64GB", None, 265),
    }
    assert all(row.category == "Value Single Stick RAM" for row in rows)


def test_spec_row_cells_with_truncated_units_give_no_rows():
    cells = [
        cell("ASUS", 19, 100, 75),
        cell("CPU>", 80, 100, 90),
        cell("7500F", 96, 100, 106),
        cell("7600", 112, 100, 122),
        cell("CACHE MB->", 19, 107, 75),
        cell("38M", 96, 107, 106),
        cell("80M", 112, 107, 122),
        cell("144", 128, 107, 138),
    ]
    assert parse_cells(cells) == []


def sized_cell(text: str, x0: float, x1: float, top: float, size: float) -> Cell:
    return Cell(text=text, x0=x0, x1=x1, top=top, bottom=top + size, size=size)


def test_table_dollar_row_skips_offer_remark_to_reach_its_name():
    cells = [
        sized_cell("Asus NUC PRO i7-1260P Barebone System", 530, 655, 500, 5),
        sized_cell("( NUC12WSH I5-1240P Barebone @ $588 )", 659, 766, 500, 5),
        sized_cell("$758", 800, 816, 498, 8),
    ]
    assert keys(parse_cells(cells)) == {
        ("Asus NUC PRO i7-1260P Barebone System", None, None, 758),
        ("NUC12WSH I5-1240P Barebone", None, None, 588),
    }


def test_system_card_price_takes_title_ending_nearest_its_right_edge():
    cells = [
        sized_cell("Intel Ultra Series Gaming Desktop", 383, 493, 1006, 8.6),
        sized_cell("ASUS NUC Mini Compact PC / BareBones", 471, 606, 1006, 8.6),
        sized_cell("Gigabyte B860M Eagle WiFi6", 361, 440, 1018, 6.5),
        sized_cell("Intel Core Ultra 7 265K", 361, 430, 1026, 6.5),
        sized_cell("Kingston 32GB DDR5", 361, 420, 1034, 6.5),
        sized_cell("Samsung 990 EVO 1TB", 361, 420, 1042, 6.5),
        sized_cell("$2,248", 473, 507, 1019, 11.9),
    ]
    assert ("Intel Ultra Series Gaming Desktop", None, None, 2248) in keys(parse_cells(cells))


def test_banner_prices_take_the_label_just_left_and_leave_table_values_alone():
    cells = [
        sized_cell("Archer NX505 AX3000 DB WiFi 5G", 578, 679, 300, 6),
        sized_cell("5-PORT", 675, 753, 296, 19.4),
        sized_cell("269", 689, 699, 300, 6),
        sized_cell("8-PORT", 727, 806, 296, 19.4),
        sized_cell("$8", 760, 786, 296, 19.4),
        sized_cell("$12", 813, 852, 296, 19.4),
    ]
    assert keys(parse_cells(cells)) == {
        ("Archer NX505 AX3000 DB WiFi 5G", None, None, 269),
        ("5-PORT", None, None, 8),
        ("8-PORT", None, None, 12),
    }


def test_banner_text_over_a_table_row_does_not_take_its_price():
    cells = [
        sized_cell("NETWORK IP/WIFI CAMERA", 578, 644, 290, 6),
        sized_cell("PRICE", 686, 699, 290, 6),
        sized_cell("DAHUA IMOU C22P Wide Angle IP Cam", 578, 663, 297, 6),
        sized_cell("2.5GB/s NETWORK SWITCH", 633, 784, 293, 19.4),
        sized_cell("59", 692, 699, 297, 6),
    ]
    assert ("DAHUA IMOU C22P Wide Angle IP Cam", None, None, 59) in keys(parse_cells(cells))
    assert all(row.price_sgd != 59 or row.product.startswith("DAHUA") for row in parse_cells(cells))


def test_name_suffix_cell_and_kit_note_join_the_item_name():
    def label_row(texts: list[str], top: float) -> list[Cell]:
        return [cell(texts[0], 140, top, 175)] + [
            cell(text, 205 + 16 * index, top, 215 + 16 * index) for index, text in enumerate(texts[1:])
        ]

    cells = (
        label_row(["SSD M.2 2280 NVMe", "500G", "1TB", "2TB"], 100)
        + [cell("CRUCIAL P3 PLUS", 140, 107, 160), cell("Gen4", 181, 107, 186)]
        + [cell("56", 205, 107, 215), cell("95", 221, 107, 231), cell("190", 237, 107, 247)]
        + [cell("CORSAIR VENG 6000", 140, 114, 175), cell("48GB*2", 215, 114, 225), cell("550", 237, 114, 247)]
    )
    assert keys(parse_cells(cells)) == {
        ("CRUCIAL P3 PLUS Gen4", "500G", None, 56),
        ("CRUCIAL P3 PLUS Gen4", "1TB", None, 95),
        ("CRUCIAL P3 PLUS Gen4", "2TB", None, 190),
        ("CORSAIR VENG 6000", "48GB*2", None, 550),
    }


def test_capacity_label_or_offer_note_before_a_price_sets_only_that_variant():
    def header_row(top: float) -> list[Cell]:
        labels = ["500G", "1TB", "2TB", "4TB"]
        return [cell("SSD EXT. PORTABLE", 140, top, 175)] + [
            cell(label, 189 + 16 * index, top, 199 + 16 * index) for index, label in enumerate(labels)
        ]

    cells = (
        header_row(100)
        + [cell("SAMSUNG T5 EVO", 140, 107, 184), cell("8TB", 189, 107, 199)]
        + [cell("699", 205, 107, 215), cell("239", 221, 107, 231), cell("369", 237, 107, 247)]
        + [cell("SAMSUNG T5 EVO", 140, 114, 184), cell("8TB @ $699", 187, 114, 216)]
        + [cell("239", 221, 114, 231), cell("369", 237, 114, 247)]
    )
    rows = parse_cells(cells)
    assert len(rows) == 6
    assert keys(rows) == {
        ("SAMSUNG T5 EVO", "8TB", None, 699),
        ("SAMSUNG T5 EVO", "2TB", None, 239),
        ("SAMSUNG T5 EVO", "4TB", None, 369),
    }


def test_promotion_flyer_with_usual_prices_gives_no_rows():
    assert parse_cells(card_cells() + [cell("UP: $59", 100, 300)]) == []


def test_up_to_speed_text_does_not_mark_a_promotion_flyer():
    rows = parse_cells(card_cells() + [cell("up to 400 MB/s", 100, 300)])
    assert len(rows) == 6


GOLDEN_FILES = sorted(GOLDEN_DIR.glob("techdeals_*.json"))


@pytest.mark.parametrize("path", GOLDEN_FILES, ids=lambda path: path.stem)
def test_golden_techdeals_page_f1(path: Path):
    payload = json.loads(path.read_text())
    pdf_path = ROOT / payload["pdf"]
    if not pdf_path.exists():
        pytest.skip("source PDF not available")
    golden = [PriceRow.model_validate(row) for row in payload["rows"] if not row.get("uncertain")]
    rows = parse_page(pdf_path, payload["page_number"])
    _, _, f1 = row_f1(rows, golden)
    assert f1 >= MIN_GOLDEN_F1


def test_poster_title_keeps_its_upper_line_and_rating():
    brand = Cell("microSD", 100, 190, 0, 20, size=20)
    capacity = Cell("512GB", 110, 180, 12, 32, size=20)
    rating = Cell("625VA", 115, 145, 34, 40, size=6)
    lines = [Line(0, 10, [brand]), Line(1, 22, [capacity]), Line(2, 37, [rating])]
    anchor = Anchor(Line(3, 45, []), 120, 175, 79.0)
    lines.append(anchor.line)
    assert stacked_title(lines, anchor, capacity, 6) == "microSD 512GB 625VA"
