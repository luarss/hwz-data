import json
from pathlib import Path

import pytest

from hwz_ocr.extract_text import extract_layout, parse_rows
from hwz_ocr.parsers import laser
from hwz_ocr.qa import row_f1
from hwz_ocr.schema import PriceRow

GOLDEN = Path(__file__).parent / "golden" / "laser_p2.json"
MIN_GOLDEN_F1 = 0.95


def products_and_prices(rows: list[PriceRow]) -> list[tuple[str, str | None, float]]:
    return [(row.product, row.variant, row.price_sgd) for row in rows]


def test_parse_rows_dispatches_laser_to_its_parser():
    layout = "  Deco BE85(3-pack)  BE22000 WF7 TRI BD 1479"
    assert parse_rows(layout, "laser") == laser.parse_rows(layout)


def test_side_by_side_panels_give_one_row_each():
    layout = (
        "   Artic P8 8 cm PWM PST Fan         10  AOC 24B36H        23.8”  117  HP Presenter   20\n"
        "   Artic P9 Max 9cm Fan              13  AOC AM420                109  Dell Mouse     12\n"
        "   Artic P12 PRO Fan                 13  BENQ RD280U              829  HP KM100       15\n"
    )
    assert products_and_prices(laser.parse_rows(layout)) == [
        ("Artic P8 8 cm PWM PST Fan", None, 10),
        ("AOC 24B36H", '23.8"', 117),
        ("HP Presenter", None, 20),
        ("Artic P9 Max 9cm Fan", None, 13),
        ("AOC AM420", None, 109),
        ("Dell Mouse", None, 12),
        ("Artic P12 PRO Fan", None, 13),
        ("BENQ RD280U", None, 829),
        ("HP KM100", None, 15),
    ]


def test_unpriced_item_does_not_borrow_the_next_panel_name():
    layout = (
        "   Item One Fan          15  Mercusys MC100      21\n"
        "   Item Two Fan          16  Mercusys MC110      22\n"
        "   Item Three Fan        17  Mercusys MC120      23\n"
        "   Desk Lamp Caption         Mercusys MC200      24\n"
    )
    rows = laser.parse_rows(layout)
    assert ("Mercusys MC200", None, 24) in products_and_prices(rows)
    assert not any("Caption" in row.product for row in rows)


def test_placeholder_price_gives_no_row():
    layout = "   Artic P14 Max 4 Pin Fan       na  Artic P14 PWM Fan    15"
    assert products_and_prices(laser.parse_rows(layout)) == [("Artic P14 PWM Fan", None, 15)]


def test_leading_number_inside_a_name_is_not_a_price():
    layout = "     Synology DS223J            2 Bay  285"
    assert products_and_prices(laser.parse_rows(layout)) == [("Synology DS223J", "2 Bay", 285)]


def test_two_prices_in_one_cell_row_are_not_guessed():
    layout = "     Seagate Barracuda          220  309  399"
    assert laser.parse_rows(layout) == []


def test_heading_sets_category():
    layout = "GRAPHICS CARD\nAsus Dual RTX5060        729\nAsus Prime RTX5070        1349"
    rows = laser.parse_rows(layout)
    assert [row.category for row in rows] == ["GRAPHICS CARD", "GRAPHICS CARD"]


def test_golden_laser_page_scores_high():
    payload = json.loads(GOLDEN.read_text())
    pdf_path = Path(payload["pdf"])
    if not pdf_path.exists():
        pytest.skip("source PDF not available")
    golden = [PriceRow.model_validate(row) for row in payload["rows"] if not row.get("uncertain")]
    rows = laser.parse_rows(extract_layout(pdf_path, payload["page_number"], vendor="laser"))
    _, _, f1 = row_f1(rows, golden)
    assert f1 >= MIN_GOLDEN_F1
