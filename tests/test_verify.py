import json
from collections.abc import Mapping

from hwz_ocr.llm.router import RouterExhausted
from hwz_ocr.schema import ExtractionMethod, PageResult, PageStatus, PriceRow
from hwz_ocr.verify import (
    MAX_ROWS_PER_REQUEST,
    CachingReader,
    apply_verification,
    build_prompt,
    parse_prices,
    product_key,
    router_reader,
)

ROWS = [PriceRow(product=f"Router {index}", price_sgd=100 + index) for index in range(40)]


class PrintedPriceRouter:
    def __init__(self, printed: Mapping[str, float | None], fail: bool = False):
        self.printed = printed
        self.fail = fail
        self.prompts: list[str] = []

    def complete(self, *, prompt, image_png, needs_vision, preferred=None):
        self.prompts.append(prompt)
        if self.fail:
            raise RouterExhausted("no provider")
        lines = [line for line in prompt.splitlines() if line[:1].isdigit()]
        prices = []
        for line in lines:
            number, product = line.split(". ", 1)
            prices.append({"i": int(number), "price_sgd": self.printed.get(product)})
        return json.dumps({"prices": prices}), "fake", "fake-vision"


def scanned_result(rows: list[PriceRow], vendor: str = "tradepac") -> PageResult:
    return PageResult(
        sha256="abc",
        vendor=vendor,
        page_number=1,
        method=ExtractionMethod.VISION_LLM,
        rows=rows,
        numeric_tokens_in_source=0,
    )


def printed_for(rows: list[PriceRow]) -> dict[str, float]:
    return {row.product: row.price_sgd for row in rows}


def test_prompt_lists_products_without_prices():
    prompt = build_prompt([product_key(row) for row in ROWS[:2]])
    assert "1. Router 0" in prompt
    assert "2. Router 1" in prompt
    assert "100" not in prompt.split("Products:")[1]


def test_parse_prices_maps_numbers_back_to_products():
    keys = [product_key(row) for row in ROWS[:3]]
    response = 'Sure: {"prices": [{"i": 1, "price_sgd": 100}, {"i": 3, "price_sgd": null}]}'
    assert parse_prices(response, keys) == {keys[0]: 100.0, keys[1]: None, keys[2]: None}


def test_clean_page_keeps_every_row():
    router = PrintedPriceRouter(printed_for(ROWS))
    result = apply_verification(scanned_result(ROWS), b"png", router_reader(router))
    assert result.status == PageStatus.DONE
    assert result.rows == ROWS


def test_single_wrong_price_is_dropped_but_page_kept():
    printed = printed_for(ROWS) | {"Router 0": 999}
    result = apply_verification(
        scanned_result(ROWS), b"png", router_reader(PrintedPriceRouter(printed))
    )
    assert result.status == PageStatus.DONE
    assert result.rows == ROWS[1:]


def test_many_wrong_prices_quarantine_the_page():
    printed = {row.product: row.price_sgd + 1 for row in ROWS}
    result = apply_verification(
        scanned_result(ROWS), b"png", router_reader(PrintedPriceRouter(printed))
    )
    assert result.status == PageStatus.QUARANTINED
    assert result.quarantine_reason.startswith("rows_verified: 40/40")


def test_products_missing_from_the_image_count_as_mismatches():
    printed = printed_for(ROWS[:30])
    result = apply_verification(
        scanned_result(ROWS), b"png", router_reader(PrintedPriceRouter(printed))
    )
    assert result.status == PageStatus.QUARANTINED


def test_text_layer_vendors_are_not_verified():
    router = PrintedPriceRouter({})
    result = apply_verification(scanned_result(ROWS, vendor="laser"), b"png", router_reader(router))
    assert result.rows == ROWS
    assert router.prompts == []


def test_unavailable_verifier_leaves_the_page_unchanged():
    router = PrintedPriceRouter({}, fail=True)
    result = apply_verification(scanned_result(ROWS), b"png", router_reader(router))
    assert result.status == PageStatus.DONE
    assert result.rows == ROWS


def test_large_pages_are_verified_in_batches():
    rows = [PriceRow(product=f"Cable {index}", price_sgd=10 + index) for index in range(200)]
    router = PrintedPriceRouter(printed_for(rows))
    result = apply_verification(scanned_result(rows), b"png", router_reader(router))
    assert result.rows == rows
    assert len(router.prompts) == -(-len(rows) // MAX_ROWS_PER_REQUEST)


def test_caching_reader_asks_only_for_new_products():
    router = PrintedPriceRouter(printed_for(ROWS))
    reader = CachingReader(router_reader(router))
    keys = [product_key(row) for row in ROWS]
    reader(b"png", keys)
    reader(b"png", keys + [("Router new", None, None)])
    assert len(router.prompts) == 2
    assert router.prompts[1].count("\n1. ") == 1
    assert "Router new" in router.prompts[1]


def test_parse_prices_ignores_text_after_the_first_json_object():
    keys = [("Widget", None, None), ("Gadget", None, None)]
    response = 'Here you go:\n{"prices": [{"i": 1, "price_sgd": 10}]}\n{"note": "extra"} trailing'
    assert parse_prices(response, keys) == {keys[0]: 10.0, keys[1]: None}
