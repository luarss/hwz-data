import json
import re
from pathlib import Path

import pdfplumber
import pytest

from hwz_ocr.qa import SPLIT_DIGIT_PRICE
from hwz_ocr.schema import SCANNED_VENDORS, VENDORS, PriceRow

GOLDEN_DIR = Path(__file__).parent / "golden"
GOLDEN_FILES = sorted(GOLDEN_DIR.glob("*.json"))
MIN_ROWS = 10
NUMBER_TOKEN = re.compile(r"\d+(?:\.\d+)?")


def load_golden(path: Path) -> dict:
    return json.loads(path.read_text())


def vendor_of(path: Path) -> str:
    return path.stem.rsplit("_p", 1)[0]


def certain_rows(payload: dict) -> list[PriceRow]:
    return [PriceRow.model_validate(row) for row in payload["rows"] if not row.get("uncertain")]


def uncertain_rows(payload: dict) -> list[dict]:
    return [row for row in payload["rows"] if row.get("uncertain")]


def page_numbers(pdf_path: str, page_number: int) -> set[float]:
    with pdfplumber.open(pdf_path) as pdf:
        text = pdf.pages[page_number - 1].extract_text() or ""
    text = SPLIT_DIGIT_PRICE.sub(r"\1\2", text)
    return {float(token) for token in NUMBER_TOKEN.findall(text.replace(",", ""))}


def test_every_vendor_has_a_golden_page():
    assert {vendor_of(path) for path in GOLDEN_FILES} == set(VENDORS)


def test_every_vendor_has_a_complete_golden_page():
    complete = {vendor_of(path) for path in GOLDEN_FILES if load_golden(path)["complete"]}
    assert complete == set(VENDORS)


@pytest.mark.parametrize("path", GOLDEN_FILES, ids=lambda path: path.stem)
def test_golden_file_is_valid(path: Path):
    payload = load_golden(path)
    vendor, page_suffix = path.stem.rsplit("_p", 1)
    assert payload["page_number"] == int(page_suffix)
    assert Path(payload["pdf"]).name.startswith(vendor + "_")
    rows = certain_rows(payload)
    assert len(rows) >= MIN_ROWS
    identities = [(row.product, row.variant, row.bundle_cpu, row.price_sgd) for row in rows]
    assert len(identities) == len(set(identities))


@pytest.mark.parametrize("path", GOLDEN_FILES, ids=lambda path: path.stem)
def test_uncertain_rows_name_a_reason_and_product(path: Path):
    for row in uncertain_rows(load_golden(path)):
        assert isinstance(row["uncertain"], str)
        assert row["product"].strip()
        assert row.get("price_sgd") is None or isinstance(row["price_sgd"], (int, float))


TEXT_LAYER_GOLDEN = [path for path in GOLDEN_FILES if vendor_of(path) not in SCANNED_VENDORS]


@pytest.mark.parametrize("path", TEXT_LAYER_GOLDEN, ids=lambda path: path.stem)
def test_golden_prices_appear_on_text_layer_page(path: Path):
    payload = load_golden(path)
    numbers = page_numbers(payload["pdf"], payload["page_number"])
    missing = [row.price_sgd for row in certain_rows(payload) if row.price_sgd not in numbers]
    assert missing == []


def test_bakeoff_scores_only_certain_rows():
    from hwz_ocr.bakeoff import load_golden_pages

    pages = load_golden_pages(None)
    assert len(pages) == len(GOLDEN_FILES)
    for page, path in zip(pages, GOLDEN_FILES):
        payload = load_golden(path)
        assert len(page.rows) == len(certain_rows(payload))
        assert len(page.uncertain_products) == len(uncertain_rows(payload))


def test_uncertain_rows_only_mask_the_same_variant():
    from hwz_ocr.bakeoff import GoldenPage, drop_uncertain

    product = "LEXAR NM620 NVME M.2 1TB ADD"
    certain = PriceRow(product=product, variant="Bundle 9 Intel System add-on", price_sgd=40)
    uncertain = PriceRow(product=product, variant="Bundle 3 Intel System add-on", price_sgd=1)
    page = GoldenPage("tradepac", Path("x.pdf"), 8, True, [certain], [uncertain])
    predicted = [certain, uncertain.model_copy(update={"price_sgd": 35})]
    assert drop_uncertain(page, predicted) == [certain]


def test_uncertain_rows_match_when_colour_moves_to_variant():
    from hwz_ocr.bakeoff import GoldenPage, drop_uncertain

    uncertain = PriceRow(product="GeForce RTX5070Ti 16GB OC TRIPLE FAN White GDDR7", price_sgd=1)
    black = PriceRow(product="GeForce RTX5070Ti 16GB OC TRIPLE FAN GDDR7", price_sgd=1799)
    page = GoldenPage("dynacore", Path("x.pdf"), 1, True, [black], [uncertain])
    white = black.model_copy(update={"variant": "White", "price_sgd": 1799})
    assert drop_uncertain(page, [black, white]) == [black]
