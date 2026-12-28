import pytest

from hwz_ocr.cli import PageSource, apply_qa
from hwz_ocr.qa import (
    check_page,
    count_numeric_tokens,
    is_cover_page,
    price_only_recall,
    restrict_to_golden_products,
    row_f1,
    without_ungrounded_rows,
)
from hwz_ocr.requalify import requalified_result
from hwz_ocr.schema import ExtractionMethod, PageResult, PageStatus, PriceRow


def make_row(product: str, price: float, bundle_cpu: str | None = None, **extra) -> PriceRow:
    return PriceRow(product=product, price_sgd=price, bundle_cpu=bundle_cpu, **extra)


def make_result(rows: list[PriceRow], numeric_tokens: int, vendor: str = "laser") -> PageResult:
    return PageResult(
        sha256="abc",
        vendor=vendor,
        page_number=2,
        method=ExtractionMethod.TEXT_LAYER,
        rows=rows,
        numeric_tokens_in_source=numeric_tokens,
    )


def check_named(report, name: str):
    return next(check for check in report.checks if check.name == name)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("$1,286", 1),
        ("S$ 908", 1),
        ("S$1,629", 1),
        ("ASUS PRIME B860M-K CSM 259", 1),
        ("BLACK $ 1 20.00", 1),
        ("240 $ 6 8.00", 2),
        ("$ 20.90", 1),
        ("X870E Z890 9800X3D", 0),
        ("DDR5-6000", 0),
        ("U5 245K U7 265KF", 0),
        ("Last Update 28 August 2026 10:46 AM", 0),
        ("Last Update 28 A u g u s t 2026", 0),
        ("Updated 19-Sep-26", 0),
        ("Date: 19/09/2026", 0),
        ("Tel : 6339 3901", 0),
        ("+65 8115 0505", 0),
        ("Whatsapp us @98168725", 0),
        ("Singapore 188504", 0),
        ("#04-69 Sim Lim Square", 0),
        ("50% discount", 0),
        ("Page 1 of 3", 0),
        ("30 Days 1 : 1 Exchange", 0),
        ("3 Years warranty", 0),
        ('16GB 650W 27" 144Hz', 0),
        ("2 x USB 3.2", 0),
        ("RTX 5060 TI 8GB 949", 1),
        ('AOC 24B36H 23.8" 117', 1),
        ("Asus Dual RTX5060 OC 8GB (White=$779) 729", 2),
        ("price 25000", 0),
        ("price 0", 0),
    ],
)
def test_count_numeric_tokens(text, expected):
    assert count_numeric_tokens(text) == expected


def test_count_numeric_tokens_counts_matrix_rows():
    line = "Gigabyte Z890 EAGLE WIFI 7 ($390) 707 814 811 1206 631 771 892"
    assert count_numeric_tokens(line) == 8


def dot_leader_page(entries: list[str]) -> str:
    filler = [f"Filler Item {chr(65 + index)} ........{100 + index}" for index in range(20)]
    return "\n".join([*entries, *filler])


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ("TP-Link Archer GE800 ..................................633", 1),
        ("Razer Atheris - Mobile Mouse ............84.9", 1),
        ("Corsair Cherry MX Blue ....... 255  Anker Lightning Cable ...32.9", 2),
        ("TP-Link UB400 .................................................6", 1),
        ("Asus TUF GAMING M3 .......................", 0),
        ("Bizgram KPC-37 ...... 120mm", 0),
    ],
)
def test_count_numeric_tokens_reads_dot_leader_prices(entry, expected):
    assert count_numeric_tokens(dot_leader_page([entry])) == 20 + expected


def test_count_numeric_tokens_ignores_dot_leaders_on_sparse_pages():
    assert count_numeric_tokens("Pi RackMate T0 .............149") == 0


def test_recall_on_dot_leader_page_counts_only_marked_prices():
    layout = dot_leader_page(["Jabra LINK 14201-33 Adapter for Avaya 14XX ......... 89"])
    rows = [make_row(f"Item {index}", 100 + index) for index in range(21)]
    report = check_page(make_result(rows, count_numeric_tokens(layout) + 40), layout, None)
    assert check_named(report, "numeric_recall").passed


def test_recall_on_dot_leader_page_catches_missing_prices():
    layout = dot_leader_page([])
    rows = [make_row(f"Item {index}", 100 + index) for index in range(11)]
    report = check_page(make_result(rows, count_numeric_tokens(layout)), layout, None)
    assert not check_named(report, "numeric_recall").passed


def test_recall_on_dot_leader_page_still_counts_price_matrices():
    matrix = "Gigabyte Z890 EAGLE WIFI 7 ($390)  810  787  935  920  1229  721  699  734  924  905"
    layout = dot_leader_page([matrix])
    rows = [make_row(f"Item {index}", 100 + index) for index in range(18)]
    report = check_page(make_result(rows, count_numeric_tokens(layout)), layout, None)
    assert not check_named(report, "numeric_recall").passed


def bundle_page(builds: int) -> str:
    lines = []
    for index in range(builds):
        lines.append(
            f"Bizgram KPC-{index}  Phantom Spirit 120  Legend 960  FSP 850  S$1{index:03d}"
        )
    return "\n".join(lines)


def test_recall_on_bizgram_bundle_page_ignores_spec_numbers():
    layout = bundle_page(24)
    rows = [make_row(f"Bizgram KPC-{index}", 1000 + index) for index in range(24)]
    result = make_result(rows, count_numeric_tokens(layout), vendor="bizgram")
    assert check_named(check_page(result, layout, None), "numeric_recall").passed


def test_recall_on_bizgram_bundle_page_catches_missing_builds():
    layout = bundle_page(24)
    rows = [make_row(f"Bizgram KPC-{index}", 1000 + index) for index in range(12)]
    result = make_result(rows, count_numeric_tokens(layout), vendor="bizgram")
    assert not check_named(check_page(result, layout, None), "numeric_recall").passed


def test_marked_price_rule_is_limited_to_bizgram():
    layout = bundle_page(24)
    rows = [make_row(f"Bizgram KPC-{index}", 1000 + index) for index in range(24)]
    result = make_result(rows, count_numeric_tokens(layout), vendor="tradepac")
    assert not check_named(check_page(result, layout, None), "numeric_recall").passed


def test_cover_page_detection():
    cover_text = "Terms & Conditions\nOpening Hours: Mon-Sun 11am - 8pm\nAddress: Sim Lim Square"
    assert is_cover_page(cover_text)
    assert not is_cover_page("Warranty 3 years\n" + " ".join(str(n) for n in range(100, 120)))
    assert not is_cover_page("Graphics cards only")
    assert not is_cover_page(None)


def test_check_page_passes_good_page():
    rows = [make_row(f"Product {index}", 100 + index) for index in range(9)]
    report = check_page(make_result(rows, 10), "irrelevant", None)
    assert report.passed, report.checks


def test_check_page_fails_low_numeric_recall():
    rows = [make_row(f"Product {index}", 100 + index) for index in range(5)]
    report = check_page(make_result(rows, 10), "text", None)
    assert not check_named(report, "numeric_recall").passed
    assert not report.passed


def test_check_page_numeric_recall_threshold_is_sixty_percent():
    rows = [make_row(f"Product {index}", 100 + index) for index in range(6)]
    report = check_page(make_result(rows, 10), "text", None)
    assert check_named(report, "numeric_recall").passed


def test_check_page_fails_many_duplicates():
    rows = [make_row("Product A", 100), make_row("Product A", 100), make_row("Product B", 100)]
    report = check_page(make_result(rows, 3), "text", None)
    assert not check_named(report, "no_dupe_rows").passed
    assert check_named(report, "numeric_recall").passed


def test_check_page_tolerates_few_source_duplicates():
    rows = [make_row(f"Product {index}", 100 + index) for index in range(10)]
    rows.append(make_row("Product 0", 100))
    report = check_page(make_result(rows, 11), "text", None)
    assert check_named(report, "no_dupe_rows").passed


def test_check_page_fails_implausible_row_count():
    rows = [make_row(f"Product {index}", 100 + index) for index in range(26)]
    report = check_page(make_result(rows, 10), "text", None)
    assert not check_named(report, "row_count_plausible").passed


def test_check_page_row_count_plausible_at_limit_and_without_tokens():
    rows = [make_row(f"Product {index}", 100 + index) for index in range(25)]
    assert check_named(check_page(make_result(rows, 10), "t", None), "row_count_plausible").passed
    assert check_named(check_page(make_result(rows, 0), None, b"png"), "row_count_plausible").passed


def test_decimal_prices_supported_in_metrics():
    golden = [make_row("Cooler Master MP 511 SF6", 19.9), make_row("SanDisk Ultra 32GB", 20.90)]
    predicted = [make_row("cooler master mp511 sf6", 19.90), make_row("SanDisk Ultra 32GB", 20.9)]
    assert row_f1(predicted, golden)[1] == 0.5
    assert price_only_recall(predicted, golden) == 1.0


def test_check_page_same_price_different_cpu_is_not_duplicate():
    rows = [make_row("Board", 500, "U5 245K"), make_row("Board", 500, "U7 265K")]
    report = check_page(make_result(rows, 2), "text", None)
    assert check_named(report, "no_dupe_rows").passed


def test_check_page_fails_insane_product_names():
    rows = [make_row("UNKNOWN", 100), make_row("ab", 120)] + [
        make_row(f"Good product {index}", 150 + index) for index in range(3)
    ]
    report = check_page(make_result(rows, 5), "text", None)
    assert not check_named(report, "product_names_sane").passed


def test_check_page_empty_content_page_fails():
    report = check_page(make_result([], 40), "lots of 100 200 300 prices", None)
    assert not check_named(report, "not_empty").passed
    assert not check_named(report, "numeric_recall").passed


def test_check_page_empty_cover_page_passes():
    cover_text = "Terms: All prices are nett. Opening Hours 11am. Address: 1 Rochor Canal Road"
    report = check_page(make_result([], 0), cover_text, None)
    assert report.passed, report.checks


def test_check_page_empty_scanned_page_fails_not_empty():
    report = check_page(make_result([], 0), None, b"png")
    assert check_named(report, "numeric_recall").passed
    assert not check_named(report, "not_empty").passed


def test_row_f1_exact_match():
    golden = [make_row("ASUS TUF B860M", 399), make_row("MSI PRO Z890-P", 459)]
    assert row_f1(list(golden), golden) == (1.0, 1.0, 1.0)


def test_row_f1_normalizes_case_punctuation_and_whitespace():
    golden = [make_row("ASUS TUF-Gaming  B860M", 399)]
    predicted = [make_row("asus tuf gaming b860m", 399)]
    assert row_f1(predicted, golden) == (1.0, 1.0, 1.0)


def test_row_f1_accepts_brand_or_variant_split_differently():
    golden = [make_row("FREEZER III PRO 240", 120, brand="Arctic", variant="BLACK")]
    predicted = [make_row("Arctic Freezer III Pro 240 Black", 120)]
    assert row_f1(predicted, golden)[2] == 1.0


def test_row_f1_requires_matching_bundle_cpu_and_price():
    golden = [make_row("Board", 500, "U5 245K"), make_row("Board", 600, "U7 265K")]
    predicted = [make_row("Board", 500, "U7 265K"), make_row("Board", 600, "U7 265K")]
    precision, recall, f1 = row_f1(predicted, golden)
    assert precision == 0.5
    assert recall == 0.5
    assert f1 == pytest.approx(0.5)


def test_row_f1_bundle_cpu_plus_spelling():
    golden = [make_row("Board", 500, "U7 270K PLUS")]
    predicted = [make_row("Board", 500, "U7 270K+")]
    assert row_f1(predicted, golden)[2] == 1.0


def test_row_f1_counts_each_prediction_once():
    golden = [make_row("Board", 500), make_row("Board", 500, variant="WHITE")]
    predicted = [make_row("Board", 500)]
    precision, recall, _ = row_f1(predicted, golden)
    assert precision == 1.0
    assert recall == 0.5


def test_row_f1_empty_inputs():
    assert row_f1([], []) == (1.0, 1.0, 1.0)
    assert row_f1([], [make_row("Board", 500)]) == (0.0, 0.0, 0.0)
    assert row_f1([make_row("Board", 500)], []) == (0.0, 0.0, 0.0)


def test_price_only_recall_uses_multiset():
    golden = [make_row("A", 100), make_row("B", 100), make_row("C", 200)]
    predicted = [make_row("X", 100), make_row("Y", 200), make_row("Z", 300)]
    assert price_only_recall(predicted, golden) == pytest.approx(2 / 3)
    assert price_only_recall([], []) == 1.0


@pytest.mark.parametrize(
    ("predicted_cpu", "golden_cpu"),
    [
        ("Intel Core Ultra 5 225F", "U5 225F"),
        ("U7 270K+", "U7 270K PLUS"),
        ("i5-14400F", "Intel Core i5 14400F"),
        ("AMD Ryzen 7 9800X3D", "9800X3D"),
        ("Ryzen 5 5500", "5500"),
    ],
)
def test_row_f1_matches_bundle_cpu_on_sku(predicted_cpu, golden_cpu):
    golden = [make_row("Board", 500, golden_cpu)]
    predicted = [make_row("Board", 500, predicted_cpu)]
    assert row_f1(predicted, golden)[2] == 1.0


@pytest.mark.parametrize(
    ("predicted_cpu", "golden_cpu"),
    [("U5 225F", "U5 225"), ("U7 270K", "U7 270K PLUS"), ("9800X3D", None)],
)
def test_row_f1_rejects_different_cpu_sku(predicted_cpu, golden_cpu):
    golden = [make_row("Board", 500, golden_cpu)]
    predicted = [make_row("Board", 500, predicted_cpu)]
    assert row_f1(predicted, golden)[2] == 0.0


def test_restrict_to_golden_products_drops_unlabelled_products():
    golden = [make_row("Gigabyte Z890 AORUS MASTER", 1035, "U5 245K")]
    predicted = [
        make_row("Gigabyte Z890 AORUS MASTER", 1142, "U7 265K"),
        make_row("MSI MAG B860 TOMAHAWK", 700, "U5 245K"),
    ]
    restricted = restrict_to_golden_products(predicted, golden)
    assert [row.product for row in restricted] == ["Gigabyte Z890 AORUS MASTER"]


GROUNDING_LAYOUT = "\n".join(
    [
        "   Aerocool Shark 14 Cm LED      15    MSI PRO MP25          24”  119",
        "   Artic P8 8 cm PWM PST Fan     10    MSI PRO MP275E14L     27”  139",
    ]
)


def grounding_rows(first_price: float = 15) -> list[PriceRow]:
    return [
        make_row("Aerocool Shark 14 Cm LED", first_price),
        make_row("Artic P8 8 cm PWM PST Fan", 10),
        make_row("MSI PRO MP25", 119),
        make_row("MSI PRO MP275E14L", 139),
    ]


def grounded_vendor_result(rows: list[PriceRow]) -> PageResult:
    return make_result(rows, len(rows)).model_copy(update={"vendor": "fuwell"})


def test_rows_grounded_passes_when_every_row_is_in_source():
    report = check_page(grounded_vendor_result(grounding_rows()), GROUNDING_LAYOUT, None)
    assert check_named(report, "rows_grounded").passed


def test_rows_grounded_fails_when_a_price_is_not_beside_its_product():
    result = grounded_vendor_result(grounding_rows(first_price=10))
    report = check_page(result, GROUNDING_LAYOUT, None)
    check = check_named(report, "rows_grounded")
    assert not check.passed
    assert "Aerocool Shark 14 Cm LED = 10" in check.detail


def test_rows_grounded_skips_vendors_whose_text_layer_is_not_reliable():
    result = make_result(grounding_rows(first_price=10), 4).model_copy(
        update={"vendor": "tradepac"}
    )
    check = check_named(check_page(result, GROUNDING_LAYOUT, None), "rows_grounded")
    assert check.passed
    assert check.detail == "vendor layout not grounded"


def test_rows_grounded_skips_pages_without_source_text():
    report = check_page(grounded_vendor_result(grounding_rows(first_price=10)), None, None)
    assert check_named(report, "rows_grounded").passed


def test_without_ungrounded_rows_drops_only_rows_missing_from_source():
    rows = grounding_rows(first_price=10)
    kept = without_ungrounded_rows(grounded_vendor_result(rows), GROUNDING_LAYOUT).rows
    assert kept == rows[1:]


def test_without_ungrounded_rows_keeps_everything_for_ungated_vendors():
    result = make_result(grounding_rows(first_price=10), 4).model_copy(
        update={"vendor": "tradepac"}
    )
    assert without_ungrounded_rows(result, GROUNDING_LAYOUT).rows == result.rows


def test_without_ungrounded_rows_keeps_everything_without_source_text():
    result = grounded_vendor_result(grounding_rows(first_price=10))
    assert without_ungrounded_rows(result, None).rows == result.rows


def letter_name(prefix: str, index: int) -> str:
    return f"{prefix} {chr(65 + index // 26)}{chr(65 + index % 26)} Series"


def borderline_page() -> tuple[PageResult, str]:
    grounded = [make_row(letter_name("Gadget", index), 100 + index) for index in range(19)]
    ghost = make_row("Phantom Widget Model", 500)
    lines = [f"{row.product}   {int(row.price_sgd)}" for row in grounded]
    lines += [f"{letter_name('Other', index)}   {200 + index}" for index in range(14)]
    result = grounded_vendor_result([*grounded, ghost]).model_copy(update={"vendor": "dynacore"})
    return result, "\n".join(lines)


def test_borderline_page_passes_checks_but_fails_after_dropping_ungrounded_row():
    result, layout = borderline_page()
    result = result.model_copy(update={"numeric_tokens_in_source": count_numeric_tokens(layout)})
    assert check_page(result, layout, None).passed
    filtered = without_ungrounded_rows(result, layout)
    assert len(filtered.rows) == 19
    assert not check_page(filtered, layout, None).passed


def test_apply_qa_quarantines_page_that_fails_after_dropping_ungrounded_rows():
    result, layout = borderline_page()
    result = result.model_copy(update={"numeric_tokens_in_source": count_numeric_tokens(layout)})
    checked = apply_qa(result, PageSource(layout_text=layout))
    assert checked.status == PageStatus.QUARANTINED
    assert "numeric_recall" in checked.quarantine_reason
    assert len(checked.rows) == 20


def test_requalified_result_fails_when_filtered_page_no_longer_passes():
    result, layout = borderline_page()
    candidate, failures = requalified_result(result, layout)
    assert failures == ["numeric_recall"]
    assert len(candidate.rows) == 20


def test_prices_covered_fails_when_source_prices_have_no_row():
    rows = grounding_rows(first_price=15)
    result = grounded_vendor_result(rows[:-3])
    check = check_named(check_page(result, GROUNDING_LAYOUT, None), "prices_covered")
    assert not check.passed


def test_prices_covered_skips_vendors_without_a_reliable_layout():
    rows = grounding_rows(first_price=15)
    result = grounded_vendor_result(rows[:-3]).model_copy(update={"vendor": "tradepac"})
    assert check_named(check_page(result, GROUNDING_LAYOUT, None), "prices_covered").passed


def mostly_grounded_page(ghosts: int) -> tuple[PageResult, str]:
    grounded = [make_row(letter_name("Gadget", index), 100 + index) for index in range(40)]
    phantoms = [make_row(letter_name("Phantom", index), 900 + index) for index in range(ghosts)]
    layout = "\n".join(f"{row.product}   {int(row.price_sgd)}" for row in grounded)
    result = grounded_vendor_result([*grounded, *phantoms]).model_copy(
        update={"vendor": "dynacore", "numeric_tokens_in_source": count_numeric_tokens(layout)}
    )
    return result, layout


def test_apply_qa_salvages_page_failing_only_the_grounding_gate():
    result, layout = mostly_grounded_page(ghosts=4)
    assert not check_named(check_page(result, layout, None), "rows_grounded").passed
    checked = apply_qa(result, PageSource(layout_text=layout))
    assert checked.status != PageStatus.QUARANTINED
    assert len(checked.rows) == 40


def test_apply_qa_still_quarantines_when_dropping_rows_breaks_another_check():
    result, layout = mostly_grounded_page(ghosts=4)
    layout += "\n" + "\n".join(f"{letter_name('Missed', i)}   {300 + i}" for i in range(40))
    result = result.model_copy(update={"numeric_tokens_in_source": count_numeric_tokens(layout)})
    checked = apply_qa(result, PageSource(layout_text=layout))
    assert checked.status == PageStatus.QUARANTINED


def test_prices_covered_ignores_numbers_below_the_price_floor():
    layout = "\n".join(
        [
            "   DisplayPort Cable V2.1        2",
            "   Aerocool Shark 14 Cm LED      15",
            "   Artic P8 8 cm PWM PST Fan     12",
        ]
    )
    rows = [make_row("Aerocool Shark 14 Cm LED", 15), make_row("Artic P8 8 cm PWM PST Fan", 12)]
    result = grounded_vendor_result(rows)
    assert check_named(check_page(result, layout, None), "prices_covered").passed


BARCODE_LAYOUT = "\n".join(
    [
        "   Aerocool Shark 14 Cm LED      15",
        "   4710700955727",
        "   Artic P8 8 cm PWM PST Fan     12",
        "   4895213700610",
    ]
)


def test_prices_covered_ignores_numbers_no_row_could_hold():
    rows = [make_row("Aerocool Shark 14 Cm LED", 15), make_row("Artic P8 8 cm PWM PST Fan", 12)]
    result = grounded_vendor_result(rows)
    assert check_named(check_page(result, BARCODE_LAYOUT, None), "prices_covered").passed


def test_prices_covered_still_flags_a_dropped_price_beside_barcodes():
    result = grounded_vendor_result([make_row("Aerocool Shark 14 Cm LED", 15)])
    assert not check_named(check_page(result, BARCODE_LAYOUT, None), "prices_covered").passed


CPU_HEADER_LAYOUT = "\n".join(
    [
        "Mainboard              Price    225     235    265K",
        "",
        "Bundle                 Alone   3.3GHz  3.4GHz  2.4GHz",
        "ASUS PRIME B860M-K      249     573     589     704",
    ]
)


def cpu_bundle_rows(prices: list[int]) -> list[PriceRow]:
    return [make_row("ASUS PRIME B860M-K", price) for price in prices]


def test_prices_covered_ignores_cpu_models_above_their_clock_speeds():
    result = grounded_vendor_result(cpu_bundle_rows([249, 573, 589, 704]))
    assert check_named(check_page(result, CPU_HEADER_LAYOUT, None), "prices_covered").passed


def test_cpu_model_number_does_not_ground_a_row():
    result = grounded_vendor_result(cpu_bundle_rows([249, 573, 589, 225]))
    report = check_page(result, CPU_HEADER_LAYOUT, None)
    assert not check_named(report, "rows_grounded").passed


def leader_layout(extra: list[str]) -> str:
    listed = [f"{letter_name('Gadget', index)} .....{100 + index}" for index in range(20)]
    return "\n".join(listed + extra)


def leader_rows(extra: list[PriceRow]) -> PageResult:
    listed = [make_row(letter_name("Gadget", index), 100 + index) for index in range(20)]
    return grounded_vendor_result(listed + extra).model_copy(update={"vendor": "bizgram"})


def test_numbers_inside_a_product_name_are_not_prices_on_dot_leader_pages():
    layout = leader_layout(["Intel  NUC  13  Rugged .....723"])
    report = check_page(leader_rows([make_row("Intel NUC 13 Rugged", 723)]), layout, None)
    assert check_named(report, "prices_covered").detail == "21/21 source prices covered"
    assert check_named(report, "rows_grounded").passed


def test_short_dot_leader_still_grounds_its_price():
    layout = leader_layout(["Chakram Wireless Gaming Mouse ..198"])
    report = check_page(leader_rows([make_row("Chakram Wireless Gaming Mouse", 198)]), layout, None)
    assert check_named(report, "rows_grounded").passed


def test_dropped_price_after_a_name_number_is_still_counted():
    layout = leader_layout(["Intel  NUC  13  Rugged .....723", "Anker  334  Charger ..59"])
    report = check_page(leader_rows([make_row("Intel NUC 13 Rugged", 723)]), layout, None)
    assert check_named(report, "prices_covered").detail == "21/22 source prices covered"


def test_bay_and_port_counts_are_not_prices():
    layout = "\n".join(
        [
            "Synology DS223J               2 Bay  259",
            "GS116LP          16 Port PoE Switch  125",
        ]
    )
    rows = [make_row("Synology DS223J 2 Bay", 259), make_row("GS116LP 16 Port PoE Switch", 125)]
    report = check_page(grounded_vendor_result(rows), layout, None)
    assert check_named(report, "prices_covered").detail == "2/2 source prices covered"
    assert check_named(report, "rows_grounded").passed


def test_bay_count_does_not_ground_a_row():
    layout = "Synology DS223J               2 Bay  259"
    result = grounded_vendor_result([make_row("Synology DS223J 2 Bay", 2)])
    assert not check_named(check_page(result, layout, None), "rows_grounded").passed


def test_spec_speeds_and_form_factors_are_not_prices():
    layout = "\n".join(
        [
            "Mini PC One     32GB     DDR5     5600     SO-DIMM     654",
            "Mini PC Two      1x      M.2      2280     PCIe        552",
        ]
    )
    rows = [make_row("Mini PC One", 654), make_row("Mini PC Two", 552)]
    result = grounded_vendor_result(rows)
    assert check_named(check_page(result, layout, None), "prices_covered").detail == (
        "2/2 source prices covered"
    )


def test_price_after_a_memory_type_is_still_counted():
    layout = "Kingston DDR4    3200\nCrucial DDR4     59"
    result = grounded_vendor_result([make_row("Crucial DDR4", 59)])
    assert not check_named(check_page(result, layout, None), "prices_covered").passed
