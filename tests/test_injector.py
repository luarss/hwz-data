import random
from pathlib import Path

import pytest

from hwz_ocr import injector
from hwz_ocr.schema import PriceRow

GOLDEN_DIR = Path(__file__).parent / "golden"


def sample_rows(count: int = 20) -> list[PriceRow]:
    return [
        PriceRow(product=f"Product {index}", price_sgd=100 + index * 7) for index in range(count)
    ]


@pytest.mark.parametrize("kind", sorted(injector.CORRUPTIONS))
def test_corruption_changes_rows_and_keeps_prices_in_range(kind):
    rows = sample_rows()
    corrupted = injector.CORRUPTIONS[kind](rows, random.Random(1))
    assert injector.rows_changed(rows, corrupted)
    assert all(1 <= row.price_sgd <= 20000 for row in corrupted)


def test_corruption_does_not_mutate_input():
    rows = sample_rows()
    snapshot = [row.model_copy() for row in rows]
    for corrupt in injector.CORRUPTIONS.values():
        corrupt(rows, random.Random(2))
    assert rows == snapshot


def test_injections_are_reproducible_for_a_seed():
    pages = {"laser_p2": sample_rows()}
    first = injector.run_injections(pages, seed=7)
    second = injector.run_injections(pages, seed=7)
    assert first == second
    assert len(first) == len(injector.CORRUPTIONS) * injector.DEFAULT_TRIALS_PER_PAGE


def test_duplicate_rows_are_caught():
    outcomes = injector.run_injections({"laser_p2": sample_rows()}, seed=3)
    duplicates = [outcome for outcome in outcomes if outcome.kind == "duplicate_rows"]
    assert all(outcome.caught for outcome in duplicates)


@pytest.mark.xfail(
    strict=True,
    reason="qa.py has no source cross-check, so in-range price/item corruption passes; "
    "measured ~13% on golden pages, target is 90%",
)
def test_qa_catches_planted_bad_rows_on_golden_pages(capsys):
    pages = injector.load_clean_pages(GOLDEN_DIR)
    outcomes = injector.run_injections(pages)
    with capsys.disabled():
        print("\n" + injector.format_outcomes(outcomes))
    assert injector.catch_rate(outcomes) >= injector.TARGET_CATCH_RATE
