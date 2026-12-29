import json
from pathlib import Path

import pytest

from hwz_ocr.extract_text import extract_layout
from hwz_ocr.parsers import laser, parse_rows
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


def test_capacity_matrix_maps_prices_to_header_labels():
    layout = (
        "  HARD DISK 3.5”          4TB  6TB  8TB\n"
        "Seagate Barracuda         220  309  399\n"
        "Seagate Sky Hawk          230\n"
    )
    rows = laser.parse_rows(layout)
    assert [(row.category, row.product, row.variant, row.price_sgd) for row in rows] == [
        ('HARD DISK 3.5"', "Seagate Barracuda", "4TB", 220),
        ('HARD DISK 3.5"', "Seagate Barracuda", "6TB", 309),
        ('HARD DISK 3.5"', "Seagate Barracuda", "8TB", 399),
        ('HARD DISK 3.5"', "Seagate Sky Hawk", "4TB", 230),
    ]


def test_bundle_grid_uses_tier_and_model_as_bundle_cpu():
    layout = (
        "Intel Core Ultra Series 2   U5    U5    U7\n"
        "DIY whole system Bundle     225F  225   265\n"
        "ASROCK H810M X WiFi         361   380   644\n"
    )
    rows = laser.parse_rows(layout)
    assert [(row.category, row.product, row.bundle_cpu, row.price_sgd) for row in rows] == [
        ("Motherboard + CPU Bundle", "ASROCK H810M X WiFi", "U5 225F", 361),
        ("Motherboard + CPU Bundle", "ASROCK H810M X WiFi", "U5 225", 380),
        ("Motherboard + CPU Bundle", "ASROCK H810M X WiFi", "U7 265", 644),
    ]


def test_spaced_digits_get_no_position_label():
    layout = (
        "  2.5” SSD       256m     1TB  2TB  4TB\n"
        "ADATA SU650                    3 7 9\n"
        "Samsung 870 Evo           579  999  1199\n"
    )
    rows = laser.parse_rows(layout)
    assert products_and_prices(rows)[0] == ("ADATA SU650", None, 379)


def test_speed_number_in_name_is_not_a_price():
    layout = (
        "      S O DIMM DDR4 / DDR5     8GB  16G  32G  48G\n"
        " Crucial DDR4 3200          21   36   73\n"
        " Klevv (Sk Hynix) DDR4 3200  26  45   85\n"
    )
    rows = laser.parse_rows(layout)
    assert products_and_prices(rows)[3:] == [
        ("Klevv (Sk Hynix) DDR4 3200", "8GB", 26),
        ("Klevv (Sk Hynix) DDR4 3200", "16G", 45),
        ("Klevv (Sk Hynix) DDR4 3200", "32G", 85),
    ]


def test_header_scan_ignores_text_of_the_next_panel():
    layout = (
        "  HARD DISK 3.5”          4TB  6TB  8TB  Asus Prime H610M\n"
        "Seagate Barracuda         149  225  255  Asus Prime B760M\n"
        "Toshiba NearLine Enterprise  209  265  295  Asus TUF B760M\n"
    )
    rows = [row for row in laser.parse_rows(layout) if row.product == "Toshiba NearLine Enterprise"]
    assert [(row.variant, row.price_sgd) for row in rows] == [
        ("4TB", 209),
        ("6TB", 265),
        ("8TB", 295),
    ]


def test_number_tiers_pair_with_suffix_models():
    layout = (
        "                                         7800  9800\n"
        "AMD for whole System Bundle  8500G 7600  x3D   X3D\n"
        "ASROCK A620AM-HVS             334   385   719   805\n"
    )
    rows = laser.parse_rows(layout)
    assert [(row.bundle_cpu, row.price_sgd) for row in rows] == [
        ("8500G", 334),
        ("7600", 385),
        ("7800 x3D", 719),
        ("9800 X3D", 805),
    ]


def test_spaced_letters_in_names_are_joined():
    layout = "A s u s Prime H610M-A WIFI D4      370\n"
    assert products_and_prices(laser.parse_rows(layout)) == [
        ("Asus Prime H610M-A WIFI D4", None, 370)
    ]


def test_spaced_zeroes_under_a_capacity_are_skipped():
    layout = "  HARD DISK 3.5           4TB  6TB  8TB\nSeagate Barracuda         0 0  309  399\n"
    assert all(row.price_sgd >= 1 for row in laser.parse_rows(layout))


def test_price_between_two_centred_name_lines_takes_the_first_as_product():
    layout = "\n".join(
        [
            "Dual Drive Luxe USB3.2 Type C / Type A,",
            "                                      13.9",
            "     Metal, Swivel Design, 5Y 64GB",
        ]
    )

    rows = [(row.product, row.variant, row.price_sgd) for row in laser.parse_rows(layout)]

    assert ("Dual Drive Luxe USB3.2 Type C / Type A", "Metal, Swivel Design, 5Y 64GB", 13.9) in rows
