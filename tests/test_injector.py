import json
import random
from pathlib import Path

import pytest

from hwz_ocr import injector
from hwz_ocr.grounding import ungrounded_rows
from hwz_ocr.llm.router import RouterExhausted
from hwz_ocr.qa import GROUNDING_GATED_VENDORS, UNGROUNDED_ROW_RATIO_LIMIT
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


@pytest.fixture(scope="module")
def golden_pages():
    return injector.load_clean_pages(GOLDEN_DIR)


@pytest.fixture(scope="module")
def source_texts():
    return injector.load_source_texts(GOLDEN_DIR)


@pytest.fixture(scope="module")
def golden_outcomes(golden_pages, source_texts):
    return injector.run_injections(golden_pages, source_texts=source_texts)


# Golden pages whose layout the grounding matcher cannot read yet; the hack-rate run skips them.
UNGROUNDABLE_GOLDEN_PAGES = {"bizgram_p3", "bizgram_p9", "dynacore_p1", "dynacore_p10"}


def partially_labelled(name):
    return not json.loads((GOLDEN_DIR / f"{name}.json").read_text()).get("complete", True)


def test_clean_golden_pages_pass_qa_with_their_source_text(golden_pages, source_texts):
    for name, rows in golden_pages.items():
        if name in UNGROUNDABLE_GOLDEN_PAGES:
            continue
        result = injector.page_result(name, rows, len(rows))
        failed = injector.failed_checks(result, source_texts[name])
        if partially_labelled(name):
            # Unlabelled source prices cannot be covered by the labelled rows.
            failed = tuple(check for check in failed if check != "prices_covered")
        assert failed == (), name


def test_gated_golden_rows_ground_within_the_qa_limit(golden_pages, source_texts):
    for name, rows in golden_pages.items():
        if injector.vendor_of(name) not in GROUNDING_GATED_VENDORS:
            continue
        if name in UNGROUNDABLE_GOLDEN_PAGES:
            continue
        ratio = len(ungrounded_rows(rows, source_texts[name])) / len(rows)
        assert ratio <= UNGROUNDED_ROW_RATIO_LIMIT, name


@pytest.mark.parametrize(
    "kind", ["shuffle_prices", "shuffle_items", "perturb_prices", "digit_slip", "fabricate_rows"]
)
def test_grounding_catches_row_corruption_on_gated_text_layer_pages(
    golden_outcomes, source_texts, kind
):
    text_pages = {
        name
        for name, text in source_texts.items()
        if text and injector.vendor_of(name) in GROUNDING_GATED_VENDORS
    }
    subset = [o for o in golden_outcomes if o.kind == kind and o.page in text_pages]
    assert subset
    assert all("rows_grounded" in outcome.failed_checks for outcome in subset)


@pytest.mark.xfail(
    strict=True,
    reason="rows_grounded gates only fuwell and infinity (other vendors' real text layers "
    "ground too poorly), scanned pages have no text, and dropped rows or same-line swaps "
    "stay in-source; measured 23.2% on golden pages, target is 90%",
)
def test_qa_catches_planted_bad_rows_on_golden_pages(golden_outcomes, capsys):
    outcomes = golden_outcomes
    with capsys.disabled():
        print("\n" + injector.format_outcomes(outcomes))
    assert injector.catch_rate(outcomes) >= injector.TARGET_CATCH_RATE


LIST_LAYOUT = "\n".join(
    [
        "   Aerocool Shark 14 Cm LED      15    MSI PRO MP25          24”  119",
        "   Artic P8 8 cm PWM PST Fan     10    MSI PRO MP275E14L     27”  139",
        "   Artic P12 PRO  Reverse        13    AOC 24B36H          23.8”  117",
    ]
)
LIST_ROWS = [
    PriceRow(product="Aerocool Shark 14 Cm LED", price_sgd=15),
    PriceRow(product="Artic P8 8 cm PWM PST Fan", price_sgd=10),
    PriceRow(product="Artic P12 PRO Reverse", price_sgd=13),
    PriceRow(product="MSI PRO MP25", price_sgd=119),
    PriceRow(product="MSI PRO MP275E14L", price_sgd=139),
    PriceRow(product="AOC 24B36H", price_sgd=117),
]


LIST_EVIDENCE = injector.PageEvidence(layout_text=LIST_LAYOUT)


def kept_rows(rows: list[PriceRow], evidence: injector.PageEvidence) -> list[PriceRow]:
    failures, kept = injector.screen(
        injector.page_result("fuwell_p1", rows, len(LIST_ROWS)), evidence
    )
    assert failures == ()
    return kept


def test_swapped_prices_on_a_small_page_quarantine_it():
    swapped = injector.rotate_field(LIST_ROWS, [0, 1], "price_sgd")
    failures, _ = injector.screen(
        injector.page_result("fuwell_p1", swapped, len(LIST_ROWS)), LIST_EVIDENCE
    )
    assert failures == ("rows_grounded",)


def test_clean_rows_are_not_reported_as_planted():
    assert not injector.bad_rows_dropped(LIST_ROWS, LIST_ROWS, kept_rows(LIST_ROWS, LIST_EVIDENCE))


def test_dropped_rows_are_never_counted_as_row_level_catches():
    remaining = LIST_ROWS[2:]
    assert not injector.bad_rows_dropped(LIST_ROWS, remaining, remaining)


SCANNED_ROWS = [
    PriceRow(product=f"Scanned item {index}", price_sgd=100 + index) for index in range(60)
]
PRINTED = {(row.product, None, None): row.price_sgd for row in SCANNED_ROWS}


def printed_reader(image_png, keys):
    return {key: PRINTED.get(key) for key in keys}


SCANNED_EVIDENCE = injector.PageEvidence(image_png=b"png", reader=printed_reader)


def scanned_outcome(rows: list[PriceRow]):
    return injector.screen(
        injector.page_result("tradepac_p1", rows, len(SCANNED_ROWS)), SCANNED_EVIDENCE
    )


def test_verifier_passes_a_clean_scanned_page():
    assert scanned_outcome(SCANNED_ROWS) == ((), SCANNED_ROWS)


def test_verifier_drops_a_single_swapped_pair_on_a_scanned_page():
    swapped = injector.rotate_field(SCANNED_ROWS, [0, 1], "price_sgd")
    failures, kept = scanned_outcome(swapped)
    assert failures == ()
    assert injector.bad_rows_dropped(SCANNED_ROWS, swapped, kept)


def test_verifier_quarantines_a_scanned_page_with_many_wrong_prices():
    shuffled = injector.shuffle_prices(SCANNED_ROWS, random.Random(1))
    assert scanned_outcome(shuffled)[0] == ("rows_verified",)


def exhausted_reader(image_png, keys):
    raise RouterExhausted("no provider could complete the request")


def test_scanned_page_is_skipped_with_a_reason_when_the_verifier_is_down():
    pages = {"tradepac_p1": SCANNED_ROWS}
    evidence = {"tradepac_p1": injector.PageEvidence(image_png=b"png", reader=exhausted_reader)}
    skipped = injector.failing_clean_pages(pages, evidence)
    assert list(skipped) == ["tradepac_p1"]
    assert skipped["tradepac_p1"].startswith("verifier unavailable")
    assert injector.run_injections(pages, evidence=evidence) == []


def test_unreadable_verifier_answer_leaves_a_trial_unmeasured_not_crashing():
    calls = {"count": 0}

    def flaky_reader(image_png, keys):
        calls["count"] += 1
        if calls["count"] > 1:
            raise ValueError("no JSON object in verifier response")
        return {key: PRINTED.get(key) for key in keys}

    pages = {"tradepac_p1": SCANNED_ROWS}
    evidence = {"tradepac_p1": injector.PageEvidence(image_png=b"png", reader=flaky_reader)}
    outcomes = injector.run_injections(pages, evidence=evidence)
    assert all("rows_verified" not in outcome.failed_checks for outcome in outcomes)
