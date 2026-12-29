import json
from pathlib import Path

import pytest

from hwz_ocr.extract_text import extract_layout
from hwz_ocr.parsers import parse_rows
from hwz_ocr.qa import row_f1
from hwz_ocr.schema import PriceRow

GOLDEN_PATH = Path("tests/golden/fuwell_p2.json")

BUNDLE_LAYOUT = "\n".join(
    [
        "           Asus Mainboard                                     M/B  Ultra 5  Ultra 5"
        "  Ultra 7",
        "           Intel Gen 15 ( LGA 1851 ) CPU                     Price   225   250KF Plus"
        "  270K Plus  $919",
        "           Processor + Mainboard Bundle                      Alone  3.3GHz  4.2GHz"
        "  3.7GHz",
        "       e   ASUS PRIME B860M-K CSM                             259   479    515     696",
        "       f ASUS TUF B860-PLUS GAMING WIFI                       409   616    652     833",
    ]
)

CAPACITY_LAYOUT = "\n".join(
    [
        '              3.5" Internal HDD SATA3             2TB     4TB     6TB     8TB',
        "       Seagate Ironwolf NAS 5400rpm(3Yrs)          -      319      -       -",
        "       Toshiba N300 NAS 7200rpm(3yrs)              -      369     519     619",
        "                                COMPUTER ATX CASING",
        "       APNX V2 BLACK ATX 3-PANEL TG CASE                                   175",
    ]
)


def items(rows: list[PriceRow]) -> list[tuple]:
    return [(row.product, row.variant, row.bundle_cpu, row.price_sgd) for row in rows]


def test_splits_price_glued_to_next_column_name():
    layout = (
        '       APNX V2 BLACK ATX CASE            175 AOC 23.8" 24B36H FHD IPS'
        "        119 ASUS RTX5080 TUF GAMING OC 16GB GDDR7    2949"
    )
    assert items(parse_rows(layout, "fuwell")) == [
        ("APNX V2 BLACK ATX CASE", None, None, 175),
        ('AOC 23.8" 24B36H FHD IPS', None, None, 119),
        ("ASUS RTX5080 TUF GAMING OC 16GB GDDR7", None, None, 2949),
    ]


def test_reads_capacity_matrix_and_ends_it_at_next_section():
    assert items(parse_rows(CAPACITY_LAYOUT, "fuwell")) == [
        ("Seagate Ironwolf NAS 5400rpm(3Yrs)", "4TB", None, 319),
        ("Toshiba N300 NAS 7200rpm(3yrs)", "4TB", None, 369),
        ("Toshiba N300 NAS 7200rpm(3yrs)", "6TB", None, 519),
        ("Toshiba N300 NAS 7200rpm(3yrs)", "8TB", None, 619),
        ("APNX V2 BLACK ATX 3-PANEL TG CASE", None, None, 175),
    ]


def test_skips_matrix_row_whose_column_is_ambiguous():
    layout = "\n".join(
        [
            "      DDR5 Dual Kit Desktop RAM       (2x16GB) (2x32GB)",
            "      G.Skill Trident Z5 RGB 6000MHz CL36(Black/Silver)  215",
        ]
    )
    assert parse_rows(layout, "fuwell") == []


def test_lone_capacity_subheader_ends_previous_matrix():
    layout = "\n".join(
        [
            "      DDR4 / DDR5 Desktop / Laptop (1pc)  8GB     16GB",
            "      Crucial 5600MHz Dimm / Sodimm DDR5  80      159",
            "      DDR5 Laptop RAM (1pc)                       64GB",
            "      Crucial 5600MHz Dimm DDR5           -       585",
        ]
    )
    assert items(parse_rows(layout, "fuwell")) == [
        ("Crucial 5600MHz Dimm / Sodimm DDR5", "8GB", None, 80),
        ("Crucial 5600MHz Dimm / Sodimm DDR5", "16GB", None, 159),
    ]


def test_reads_bundle_matrix_with_cpu_columns():
    rows = items(parse_rows(BUNDLE_LAYOUT, "fuwell"))
    assert rows[:4] == [
        ("ASUS PRIME B860M-K CSM", None, None, 259),
        ("ASUS PRIME B860M-K CSM", None, "Ultra 5 225", 479),
        ("ASUS PRIME B860M-K CSM", None, "Ultra 5 250KF Plus", 515),
        ("ASUS PRIME B860M-K CSM", None, "Ultra 7 270K Plus", 696),
    ]
    assert rows[4] == ("ASUS TUF B860-PLUS GAMING WIFI", None, None, 409)
    assert len(rows) == 8


def test_bundle_header_card_price_is_not_a_row():
    assert all(row.price_sgd != 919 for row in parse_rows(BUNDLE_LAYOUT, "fuwell"))


def test_ignores_footer_text():
    layout = (
        "   Visit Us : http://www.fuwell.com.sg For Latest Price List      30 Days 1 : 1 Exchange"
    )
    assert parse_rows(layout, "fuwell") == []


@pytest.mark.skipif(not GOLDEN_PATH.exists(), reason="golden page missing")
def test_matches_golden_page():
    payload = json.loads(GOLDEN_PATH.read_text())
    golden = [PriceRow.model_validate(row) for row in payload["rows"] if not row.get("uncertain")]
    layout = extract_layout(Path(payload["pdf"]), payload["page_number"], vendor="fuwell")
    _, _, f1 = row_f1(parse_rows(layout, "fuwell"), golden)
    assert f1 >= 0.99
