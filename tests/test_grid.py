import json
from pathlib import Path

import pdfplumber
import pytest

from hwz_ocr.grid import parse_grid

ROOT = Path(__file__).parent.parent
GOLDEN = ROOT / "tests" / "golden" / "bizgram_p1.json"
LEFT_PANEL_MAX_X = 290


def row_key(product, bundle_cpu, price):
    return (product, bundle_cpu or "", float(price))


def test_parse_grid_reproduces_golden_bizgram_matrix():
    golden = json.loads(GOLDEN.read_text())
    pdf_path = ROOT / golden["pdf"]
    if not pdf_path.exists():
        pytest.skip("source PDF not available")
    with pdfplumber.open(pdf_path) as pdf:
        words = pdf.pages[golden["page_number"] - 1].extract_words(x_tolerance=1.5)
    rows = parse_grid([w for w in words if w["x0"] < LEFT_PANEL_MAX_X])
    parsed = {row_key(r.product, r.bundle_cpu, r.price_sgd) for r in rows}
    expected = {
        row_key(r["product"], r.get("bundle_cpu"), r["price_sgd"])
        for r in golden["rows"]
        if r["category"] != "CPU"
    }
    assert expected <= parsed


def test_parse_grid_returns_nothing_without_grid_rows():
    assert parse_grid([]) == []
