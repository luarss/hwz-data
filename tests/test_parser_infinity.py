import json
from pathlib import Path

import pytest

from hwz_ocr.extract_text import extract_layout
from hwz_ocr.parsers import parse_rows
from hwz_ocr.qa import row_f1
from hwz_ocr.schema import PriceRow

GOLDEN_PATH = Path("tests/golden/infinity_p2.json")

BUNDLE_LAYOUT = "\n".join(
    [
        "     Intel 14th Gen                          M/B     14400            14600K",
        "     CPU + Mainboard Bundle (3 Years)        Price  10C/16T           14C/20T",
        "     ASUS ROG STRIX B760-I GAMING WIFI       389      637               717",
        "     ASUS ROG MAXIMUS Z790 DARK HERO         1085    1,278             1,358",
    ]
)


def items(rows: list[PriceRow]) -> list[tuple]:
    return [(row.product, row.variant, row.bundle_cpu, row.price_sgd) for row in rows]


def test_reads_bundle_matrix_with_cpu_columns():
    assert items(parse_rows(BUNDLE_LAYOUT, "infinity")) == [
        ("ASUS ROG STRIX B760-I GAMING WIFI", None, None, 389),
        ("ASUS ROG STRIX B760-I GAMING WIFI", None, "14400", 637),
        ("ASUS ROG STRIX B760-I GAMING WIFI", None, "14600K", 717),
        ("ASUS ROG MAXIMUS Z790 DARK HERO", None, None, 1085),
        ("ASUS ROG MAXIMUS Z790 DARK HERO", None, "14400", 1278),
        ("ASUS ROG MAXIMUS Z790 DARK HERO", None, "14600K", 1358),
    ]


def test_splits_inline_alternative_price_into_variant_row():
    layout = "            Asus Dual RTX5060 OC 8GB (White=$779)         729"
    assert items(parse_rows(layout, "infinity")) == [
        ("Asus Dual RTX5060 OC 8GB", None, None, 729),
        ("Asus Dual RTX5060 OC 8GB", "White", None, 779),
    ]


def test_maps_paired_price_onto_name_alternatives():
    layout = "      CM NR200/NR200P w/TG/U3 (ITX)              119 /149"
    assert items(parse_rows(layout, "infinity")) == [
        ("CM NR200/NR200P w/TG/U3 (ITX)", "NR200", None, 119),
        ("CM NR200/NR200P w/TG/U3 (ITX)", "NR200P", None, 149),
    ]


def test_splits_price_run_inside_merged_cell():
    layout = "   Dynabook Boost X60 Ultra USB 4 295 460 818 Kingston SDC10G2 Card      15"
    rows = items(parse_rows(layout, "infinity"))
    assert ("Kingston SDC10G2 Card", None, None, 15) in rows
    assert all("295" not in product for product, *_ in rows)


def test_refuses_ocr_text_layer():
    layout = "\n".join(
        [
            "   Deepcool CGSJO 4F Al)( (B/\\V)        109   Logitech G502 XG aming MoUse {B/W)   105",
            "   IN-Win Chopin MAX w/200W PSU {ITX)     169   Corsair SF750 SFXATX3.0 {7Yrs)       279",
            "   Silverstone SSL-ALGIMB AITA(M-ATX)     170 ••  Logitech GS02 X Plus {B/W)         249",
        ]
    )
    assert parse_rows(layout, "infinity") == []


def test_keeps_capacity_column_only_when_position_is_exact():
    layout = "\n".join(
        [
            "     M.2 PCI-E Gen 4 NVME Solid State Drive  500GB 1TB 2TB 4TB",
            "     Samsung 990 Pro (5yrs) (7450MB/S)               518 1034",
            "     Crucial T500 Pro (5yr)(7200-7400MB/S)  199  299 499 989",
        ]
    )
    assert items(parse_rows(layout, "infinity")) == [
        ("Crucial T500 Pro (5yr)(7200-7400MB/S)", "500GB", None, 199),
        ("Crucial T500 Pro (5yr)(7200-7400MB/S)", "1TB", None, 299),
        ("Crucial T500 Pro (5yr)(7200-7400MB/S)", "2TB", None, 499),
        ("Crucial T500 Pro (5yr)(7200-7400MB/S)", "4TB", None, 989),
    ]


@pytest.mark.skipif(not GOLDEN_PATH.exists(), reason="golden page missing")
def test_matches_golden_page():
    payload = json.loads(GOLDEN_PATH.read_text())
    golden = [PriceRow.model_validate(row) for row in payload["rows"] if not row.get("uncertain")]
    layout = extract_layout(Path(payload["pdf"]), payload["page_number"], vendor="infinity")
    _, _, f1 = row_f1(parse_rows(layout, "infinity"), golden)
    assert f1 >= 0.98
