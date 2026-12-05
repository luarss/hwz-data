import random

import pytest

from hwz_ocr.hackrate import (
    MUTATIONS,
    TARGET_CATCH_RATE,
    CorpusPage,
    catch_rate,
    fabricate_rows,
    load_corpus,
    passes_qa,
    run_trials,
    shift_bundle_columns,
    shuffle_prices,
    swap_items,
)
from hwz_ocr.schema import MAX_PRICE_SGD, MIN_PRICE_SGD, ExtractionMethod, PriceRow

SAMPLE_STRIDE = 10
MEASURED_SAMPLE_CATCH_RATE = 0.009


def make_rows(count: int = 10) -> list[PriceRow]:
    return [
        PriceRow(product=f"Product {index}", variant="1TB", price_sgd=100 + 7 * index)
        for index in range(count)
    ]


def make_page(rows: list[PriceRow]) -> CorpusPage:
    layout_text = "\n".join(f"{row.product} {row.variant} {row.price_sgd}" for row in rows)
    return CorpusPage("laser", "abc", 1, ExtractionMethod.TEXT_LAYER, rows, len(rows), layout_text)


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_mutations_plant_in_range_rows(name):
    rows = make_rows()
    for index in range(0, len(rows), 2):
        rows[index] = rows[index].model_copy(
            update={"product": "Board A", "bundle_cpu": f"CPU {index}"}
        )
    donors = [PriceRow(product="Donor Item", price_sgd=55)]
    mutated = MUTATIONS[name](rows, random.Random(1), donors)
    assert mutated is not None
    assert mutated != rows
    assert all(MIN_PRICE_SGD <= row.price_sgd <= MAX_PRICE_SGD for row in mutated)


def test_mutations_are_deterministic_for_a_seed():
    rows = make_rows()
    first = shuffle_prices(rows, random.Random(7), [])
    second = shuffle_prices(rows, random.Random(7), [])
    assert first == second


def test_shuffle_skips_pages_with_a_single_price():
    rows = [PriceRow(product=f"Product {index}", price_sgd=99) for index in range(5)]
    assert shuffle_prices(rows, random.Random(1), []) is None


def test_swap_keeps_prices_and_moves_products():
    rows = make_rows()
    mutated = swap_items(rows, random.Random(3), [])
    assert sorted(row.price_sgd for row in mutated) == sorted(row.price_sgd for row in rows)
    assert [row.product for row in mutated] != [row.product for row in rows]


def test_shift_needs_bundle_rows():
    assert shift_bundle_columns(make_rows(), random.Random(1), []) is None


def test_fabricate_only_adds_unseen_items():
    rows = make_rows()
    donors = rows[:3] + [PriceRow(product="New Item", price_sgd=42)]
    mutated = fabricate_rows(rows, random.Random(1), donors)
    assert mutated[: len(rows)] == rows
    assert [row.product for row in mutated[len(rows) :]] == ["New Item"]


def test_unmutated_page_passes_qa():
    page = make_page(make_rows())
    assert passes_qa(page, page.rows)


def test_trials_skip_pages_that_fail_qa_unmodified():
    page = make_page(make_rows())
    page.numeric_tokens = 1000
    trials, rejected = run_trials([page])
    assert trials == []
    assert rejected == 1


@pytest.fixture(scope="module")
def sample_catch_rate() -> float:
    trials, _ = run_trials(load_corpus(stride=SAMPLE_STRIDE))
    return catch_rate(trials)


def test_hack_rate_does_not_regress(sample_catch_rate):
    assert sample_catch_rate >= MEASURED_SAMPLE_CATCH_RATE


@pytest.mark.xfail(strict=True, reason="qa.py catches about 1% of planted rows; target is 90%")
def test_hack_rate_meets_target(sample_catch_rate):
    assert sample_catch_rate >= TARGET_CATCH_RATE


def test_equal_price_swap_is_not_counted_as_a_trial():
    rows = [
        PriceRow(product="Product Alpha", price_sgd=100),
        PriceRow(product="Product Beta", price_sgd=100),
    ]
    page = make_page(rows)
    trials, _ = run_trials([page])
    assert [trial.mutation for trial in trials if trial.mutation == "swap_items"] == []
