import json
from pathlib import Path

import pytest

from hwz_ocr.parsers.bizgram import parse_page, parse_words
from hwz_ocr.qa import row_f1
from hwz_ocr.schema import PriceRow

ROOT = Path(__file__).parent.parent
GOLDEN_DIR = ROOT / "tests" / "golden"
BLACK = (0.0, 0.0, 0.0)
WHITE = (1.0, 1.0, 1.0)
CHAR_WIDTH = 2.5
MIN_GOLDEN_F1 = {"bizgram_p3": 0.95, "bizgram_p5": 0.95}


def word(text: str, x0: float, top: float, color=BLACK) -> dict:
    return {
        "text": text,
        "x0": x0,
        "x1": x0 + len(text) * CHAR_WIDTH,
        "top": top,
        "non_stroking_color": color,
    }


def right_aligned(text: str, x1: float, top: float) -> dict:
    return word(text, x1 - len(text) * CHAR_WIDTH, top)


def list_line(name: str, price: str, x0: float, x1: float, top: float) -> list[dict]:
    words = []
    position = x0
    for part in name.split():
        words.append(word(part, position, top))
        position += (len(part) + 1) * CHAR_WIDTH
    words.append(right_aligned(price, x1, top))
    return words


def summary(rows: list[PriceRow]) -> list[tuple]:
    return [(row.category, row.product, row.price_sgd) for row in rows]


def two_column_page() -> list[dict]:
    words = [word("Graphic", 20, 10, WHITE), word("Cards", 40, 10, WHITE)]
    words += list_line("ASROCK RX 9060 XT 8GB", ".........745", 10, 100, 16)
    words += list_line("XFX Swift RX 9070XT 16G", "....1,463", 10, 100, 22)
    words += list_line("Sapphire Pulse 12G", ".2489", 10, 100, 28)
    words += list_line("CORSAIR NAUTILUS 240", ".....$105", 110, 200, 16)
    words += list_line("Deepcool AK400 G2", "44", 110, 200, 22)
    words += list_line("Reolink P320 Camera", "....69.99", 110, 200, 28)
    words += list_line("Reolink P330 Camera", "....99.99", 110, 200, 34)
    return words


def test_reads_dot_leader_prices_in_each_column():
    assert summary(parse_words(two_column_page())) == [
        ("Graphic Cards", "ASROCK RX 9060 XT 8GB", 745),
        ("Graphic Cards", "XFX Swift RX 9070XT 16G", 1463),
        ("Graphic Cards", "Sapphire Pulse 12G", 2489),
        (None, "CORSAIR NAUTILUS 240", 105),
        (None, "Deepcool AK400 G2", 44),
        (None, "Reolink P320 Camera", 69.99),
        (None, "Reolink P330 Camera", 99.99),
    ]


def test_joins_two_line_items():
    words = []
    for index in range(4):
        top = 10 + index * 12
        words += list_line(f"Xiaomi Mouse {index} Black", "", 10, 100, top)[:-1]
        words += list_line(f"BHR891{index}GL 1 year", f"........{20 + index}", 10, 100, top + 6)
    rows = parse_words(words)
    assert summary(rows)[:2] == [
        (None, "Xiaomi Mouse 0 Black BHR8910GL 1 year", 20),
        (None, "Xiaomi Mouse 1 Black BHR8911GL 1 year", 21),
    ]
    assert len(rows) == 4


def test_unpriced_line_in_single_line_list_becomes_category():
    words = list_line("Asus Monitor A", ".......509", 10, 100, 10)
    words += list_line("Asus Monitor B", ".......618", 10, 100, 16)
    words += list_line("Network Storage", "", 10, 100, 22)[:-1]
    words += list_line("Qnap TS-216G NAS", ".......490", 10, 100, 28)
    words += list_line("Qnap TS-233 NAS", ".......375", 10, 100, 34)
    assert summary(parse_words(words))[2:] == [
        ("Network Storage", "Qnap TS-216G NAS", 490),
        ("Network Storage", "Qnap TS-233 NAS", 375),
    ]


def test_skips_matrix_number_runs():
    words = list_line("Item One", ".......10", 10, 100, 10)
    words += list_line("Item Two", ".......20", 10, 100, 16)
    words += list_line("Item Three", ".......30", 10, 100, 22)
    words += list_line("KLEVV DDR5 6000 675", "1429", 10, 100, 28)
    assert [row.product for row in parse_words(words)] == ["Item One", "Item Two", "Item Three"]


def test_returns_nothing_without_prices():
    assert parse_words([word("BIZGRAM", 10, 10), word("ASIA", 40, 10)]) == []


def certain_golden_rows(payload: dict) -> list[PriceRow]:
    return [PriceRow.model_validate(row) for row in payload["rows"] if not row.get("uncertain")]


@pytest.mark.parametrize("name", sorted(MIN_GOLDEN_F1))
def test_golden_list_pages_score_high(name: str):
    payload = json.loads((GOLDEN_DIR / f"{name}.json").read_text())
    pdf_path = ROOT / payload["pdf"]
    if not pdf_path.exists():
        pytest.skip("source PDF not available")
    rows = parse_page(pdf_path, payload["page_number"])
    _, _, f1 = row_f1(rows, certain_golden_rows(payload))
    assert f1 >= MIN_GOLDEN_F1[name]
