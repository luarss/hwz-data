import json
from pathlib import Path

import pytest

from hwz_ocr.parsers.bizgram import (
    Line,
    Word,
    column_layout_text,
    parse_page,
    parse_words,
    rejoin_split_price,
)
from hwz_ocr.qa import row_f1
from hwz_ocr.schema import PriceRow

ROOT = Path(__file__).parent.parent
GOLDEN_DIR = ROOT / "tests" / "golden"
BLACK = (0.0, 0.0, 0.0)
WHITE = (1.0, 1.0, 1.0)
CHAR_WIDTH = 2.5
MIN_GOLDEN_F1 = {"bizgram_p3": 0.95, "bizgram_p5": 0.95, "bizgram_p9": 0.95}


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
        code_line = f"BHR891{index}GL 6941812792{index}16 1 year"
        words += list_line(code_line, f"........{20 + index}", 10, 100, top + 6)
    rows = parse_words(words)
    assert [(row.product, row.variant, row.warranty, row.price_sgd) for row in rows[:2]] == [
        ("Xiaomi Mouse 0 Black", "BHR8910GL", "1 year", 20),
        ("Xiaomi Mouse 1 Black", "BHR8911GL", "1 year", 21),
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
    words += list_line("KLEVV DDR5 6000 675 900", "1429", 10, 100, 28)
    assert [row.product for row in parse_words(words)] == ["Item One", "Item Two", "Item Three"]


def test_reads_price_on_its_own_line():
    words = list_line("DeskPi RackMate T0", ".......249", 10, 100, 10)
    words += list_line("DeskPi RackMate T1", ".......359", 10, 100, 16)
    words += list_line("DeskPi Rack Shelf 10inch 1U", "", 10, 100, 22)[:-1]
    words += [word("49", 10, 28)]
    words += list_line("DeskPi 12 Port Patch Panel", ".......49", 10, 100, 34)
    assert summary(parse_words(words))[2] == (None, "DeskPi Rack Shelf 10inch 1U", 49)


def test_drops_item_closed_by_empty_leader():
    words = list_line("Unitek Y-3026 Dock", "", 10, 100, 10)[:-1]
    words += list_line("UASP Offline Clone", ".......53.8", 10, 100, 16)
    words += list_line("Unitek Y-3004 Cable", ".......32.5", 10, 100, 19)
    words += list_line("Unitek S1203ABK Enclosure", "", 10, 100, 22)[:-1]
    words += list_line("Unitek", "..........", 10, 100, 28)
    words += list_line("Unitek U305 Extension", "", 10, 100, 34)[:-1]
    words += list_line("Cable 5 M", ".......33.9", 10, 100, 40)
    assert [(row.product, row.price_sgd) for row in parse_words(words)] == [
        ("Unitek Y-3026 Dock", 53.8),
        ("Unitek Y-3004 Cable", 32.5),
        ("Unitek U305 Extension", 33.9),
    ]


def card(title: str, name: str, left: float, price: str) -> list[dict]:
    words = [word(part, left + 20 + index * 22, 10) for index, part in enumerate(title.split())]
    words += [word(part, left + 18 + index * 22, 16) for index, part in enumerate(name.split())]
    words += [word("MSI", left, 22), word("B650I", left + 10, 22), word(price, left, 40)]
    return words


def test_reads_system_cards():
    words = card("Fortune PC", "Bizgram AU3", 10, "S$1705") + card(
        "Fortune PC", "Bizgram AU4", 110, "S$1465"
    )
    assert summary(parse_words(words)) == [
        ("Fortune PC", "Fortune PC Bizgram AU3", 1705),
        ("Fortune PC", "Fortune PC Bizgram AU4", 1465),
    ]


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


def test_price_digit_split_onto_the_resolution_is_rejoined():
    touching = [Word("8MP2", 32, 42, 0), Word("59.99", 42, 54, 0)]
    apart = [Word("8MP2", 32, 42, 0), Word("59.99", 46, 58, 0)]
    assert [w.text for w in rejoin_split_price(Line(0, touching)).words] == ["8MP", "259.99"]
    assert [w.text for w in rejoin_split_price(Line(0, apart)).words] == ["8MP2", "59.99"]


def test_column_layout_keeps_a_wrapped_name_beside_its_price():
    words = []
    for index in range(3):
        top = 10 + index * 20
        words += [
            word("Left", 10, top),
            word("....10", 40, top),
            word("Right", 100, top + 5),
            word("Wrapped", 100, top + 10),
            word("....20", 140, top + 10),
        ]
    text = column_layout_text(words)
    assert "Right\nWrapped ....20" in text
    assert "Left ....10" in text


def test_column_layout_keeps_words_past_the_last_price_column():
    words = [word("....10", 40, 10 + index * 10) for index in range(3)]
    words.append(word("Footer", 300, 60))
    assert "Footer" in column_layout_text(words)
