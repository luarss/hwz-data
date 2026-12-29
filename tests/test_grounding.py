import pytest

from hwz_ocr.capacity_columns import capacity_entries
from hwz_ocr.grounding import SourceLayout, ungrounded_rows
from hwz_ocr.schema import PriceRow

LIST_LAYOUT = "\n".join(
    [
        "   CASING FAN                          MONITORS",
        "   Aerocool Shark 14 Cm LED      15    MSI PRO MP25          24”  119",
        "   Artic P8 8 cm PWM PST Fan     10    MSI PRO MP275E14L     27”  139",
        "   Artic P12 PRO  Reverse        13    AOC 24B36H          23.8”  117",
    ]
)

MATRIX_LAYOUT = "\n".join(
    [
        "   Intel Z890 Motherboard              U5 245K  U7 265K  U9 285K",
        "   ASUS PRIME Z890-P WIFI7      OFFER     509      544     1147",
        "   MSI PRO Z890-P WIFI7         OFFER     493      528     1131",
    ]
)

CARD_LAYOUT = "\n".join(
    [
        "      FREEZER III PRO 240              FX240 LCD",
        "        BLACK  $ 1 20.00               BLACK  $  85.00",
        "                                       WHITE  $  95.00",
    ]
)


def row(product: str, price: float, **fields) -> PriceRow:
    return PriceRow(product=product, price_sgd=price, **fields)


def test_list_rows_ground_on_their_own_line():
    rows = [
        row("Aerocool Shark 14 Cm LED", 15),
        row("Artic P8 8 cm PWM PST Fan", 10),
        row("Artic P12 PRO Reverse", 13),
        row("MSI PRO MP275E14L", 139),
    ]
    assert ungrounded_rows(rows, LIST_LAYOUT) == []


def test_price_from_neighbouring_row_is_not_grounded():
    swapped = row("Artic P8 8 cm PWM PST Fan", 15)
    assert ungrounded_rows([swapped], LIST_LAYOUT) == [swapped]


def test_price_absent_from_source_is_not_grounded():
    perturbed = row("Aerocool Shark 14 Cm LED", 17)
    assert ungrounded_rows([perturbed], LIST_LAYOUT) == [perturbed]


def test_product_absent_from_source_is_not_grounded():
    invented = row("Noctua NF-A12x25 Chromax", 15)
    assert ungrounded_rows([invented], LIST_LAYOUT) == [invented]


def test_digits_in_product_must_match():
    wrong_model = row("Artic P14 PRO Reverse", 13)
    assert ungrounded_rows([wrong_model], LIST_LAYOUT) == [wrong_model]


def test_matrix_rows_ground_through_the_line_label():
    rows = [
        row("ASUS PRIME Z890-P WIFI7", 509, bundle_cpu="U5 245K"),
        row("ASUS PRIME Z890-P WIFI7", 1147, bundle_cpu="U9 285K"),
        row("MSI PRO Z890-P WIFI7", 528, bundle_cpu="U7 265K"),
    ]
    assert ungrounded_rows(rows, MATRIX_LAYOUT) == []


def test_matrix_price_from_other_board_is_not_grounded():
    swapped = row("MSI PRO Z890-P WIFI7", 544, bundle_cpu="U7 265K")
    assert ungrounded_rows([swapped], MATRIX_LAYOUT) == [swapped]


def test_card_layout_variants_ground_under_their_product():
    rows = [
        row("FREEZER III PRO 240", 120, variant="BLACK"),
        row("FX240 LCD", 85, variant="BLACK"),
        row("FX240 LCD", 95, variant="WHITE"),
    ]
    assert ungrounded_rows(rows, CARD_LAYOUT) == []


def test_card_layout_price_from_other_card_is_not_grounded():
    swapped = row("FREEZER III PRO 240", 95, variant="BLACK")
    assert ungrounded_rows([swapped], CARD_LAYOUT) == [swapped]


def test_layout_without_prices_has_no_priced_blocks():
    assert not SourceLayout("Terms and conditions apply").has_prices
    assert SourceLayout(LIST_LAYOUT).has_prices


SLASH_LAYOUT = "\n".join(
    [
        "   Lian-Li PC-O11 Air Mini TG ATX (B/W)        149/165   Corsair SF850 850W  269",
        "   Seasonic Focus GX-650/750w 80+ Gold Fully Modular 185/199 Asus ROG Thor  399",
    ]
)

TALL_CARD_LAYOUT = "\n".join(
    [
        "   AMD Simple Value PC              Office Desktop",
        "     ASRock B450M-HDV R4.0            Gigabyte H510M H",
        "     AMD Ryzen 3 3200G                Intel I5-10400",
        "     Crucial 8GB DDR4-3200            Crucial 8GB DDR4-3200",
        "     256GB NVMe M.2 SSD               256GB NVMe M.2 SSD",
        "     ROKU M-Atx TG Case               Silverstone PS16B",
        "          $328                             $468",
    ]
)

WRAPPED_INLINE_LAYOUT = "\n".join(
    [
        "   Asus NUC Mini Desktop          Zotac RTX3050 6GB GDDR6",
        "                                  ",
        "                                  Lowprofile GPU @ $275",
    ]
)


def test_slash_price_cell_grounds_each_variant():
    rows = [
        row("Lian-Li PC-O11 Air Mini TG ATX", 149, variant="Black"),
        row("Lian-Li PC-O11 Air Mini TG ATX", 165, variant="White"),
        row("Seasonic Focus GX-650/750w 80+ Gold Fully Modular", 185, variant="650W"),
        row("Seasonic Focus GX-650/750w 80+ Gold Fully Modular", 199, variant="750W"),
    ]
    assert ungrounded_rows(rows, SLASH_LAYOUT) == []


def test_slash_price_cell_does_not_ground_other_prices():
    wrong = row("Lian-Li PC-O11 Air Mini TG ATX", 269, variant="Black")
    assert ungrounded_rows([wrong], SLASH_LAYOUT) == [wrong]


def test_tall_card_price_grounds_under_its_column():
    rows = [row("AMD Simple Value PC", 328), row("Office Desktop", 468)]
    assert ungrounded_rows(rows, TALL_CARD_LAYOUT) == []


def test_tall_card_price_from_other_column_is_not_grounded():
    swapped = row("AMD Simple Value PC", 468)
    assert ungrounded_rows([swapped], TALL_CARD_LAYOUT) == [swapped]


def test_inline_price_on_wrapped_line_below_grounds():
    assert ungrounded_rows([row("Zotac RTX3050 6GB GDDR6", 275)], WRAPPED_INLINE_LAYOUT) == []


def test_inline_price_in_other_column_is_not_grounded():
    stolen = row("Asus NUC Mini Desktop", 275)
    assert ungrounded_rows([stolen], WRAPPED_INLINE_LAYOUT) == [stolen]


def test_slash_specification_is_not_a_price():
    layout = "   Arctic Case Fan 120/140 mm PWM       35"
    assert ungrounded_rows([row("Arctic Case Fan 120/140 mm PWM", 35)], layout) == []
    wrong = row("Arctic Case Fan 120/140 mm PWM", 120)
    assert ungrounded_rows([wrong], layout) == [wrong]


def test_priced_product_does_not_take_inline_price_from_line_below():
    layout = "\n".join(
        [
            "   Alpha Gaming Desktop $999",
            "   Beta Office Desktop @ $468",
        ]
    )
    wrong = row("Alpha Gaming Desktop", 468)
    assert ungrounded_rows([wrong], layout) == [wrong]


def test_tall_card_does_not_take_next_products_price():
    layout = "\n".join(
        [
            "   Alpha Gaming Desktop",
            "     ASRock B450M-HDV",
            "     AMD Ryzen 3 3200G",
            "     Crucial 8GB DDR4",
            "     256GB NVMe SSD",
            "     ROKU M-Atx Case",
            "   Beta Office Desktop  468",
        ]
    )
    wrong = row("Alpha Gaming Desktop", 468)
    assert ungrounded_rows([wrong], layout) == [wrong]


SIBLING_LAYOUT = "\n".join(
    [
        "   Asus TUF RTX5070 OC 12GB          1529",
        "   Asus TUF RTX5070 Ti OC 16GB       2099",
        "   Deco X10(3-pack)  AX1500 WF6       155",
        "   Deco X10(2-pack)  AX1500 WF6       112",
    ]
)


def test_exact_name_match_does_not_take_a_siblings_price():
    stolen = row("Asus TUF RTX5070 OC 12GB", 2099)
    assert ungrounded_rows([stolen], SIBLING_LAYOUT) == [stolen]


def test_ambiguous_name_grounds_against_any_full_match():
    rows = [row("AX1500 WF6", 155), row("AX1500 WF6", 112)]
    assert ungrounded_rows(rows, SIBLING_LAYOUT) == []


def test_ambiguous_name_still_rejects_an_absent_price():
    wrong = row("AX1500 WF6", 1529)
    assert ungrounded_rows([wrong], SIBLING_LAYOUT) == [wrong]


def test_price_glued_to_name_by_one_space_grounds():
    layout = "   JCD387ESK UltraDrive Kit USB C Modular Dock 8 in 1 58     USB4.0 240W CABLE   39"
    assert (
        ungrounded_rows([row("JCD387ESK UltraDrive Kit USB C Modular Dock 8 in 1", 58)], layout)
        == []
    )


STACKED_LAYOUT = "\n".join(
    [
        "   Fortune PC               Fortune PC",
        "   Bizgram AU3              Bizgram AU4",
        "   MSI B650I EDGE WIFI      Asus ROG STRIX B850",
        "   Casing come with Fan     Casing come with Fan",
        "",
        "   S$2705                   S$2465",
    ]
)


def test_card_name_above_a_price_only_line_grounds_its_price():
    assert ungrounded_rows([row("Fortune PC Bizgram AU3", 2705)], STACKED_LAYOUT) == []
    assert ungrounded_rows([row("Fortune PC Bizgram AU4", 2465)], STACKED_LAYOUT) == []


def test_card_name_does_not_take_the_neighbouring_cards_price():
    wrong = row("Fortune PC Bizgram AU3", 2465)
    assert ungrounded_rows([wrong], STACKED_LAYOUT) == [wrong]


STACKED_TALL_LAYOUT = "\n".join(
    ["   Carbon Gaming            EDGE Gaming", "   Bizgram MPLC1            Bizgram MPCL2"]
    + [f"   Spec line {n} of the card  Other spec {n} here" for n in range(24)]
    + ["", "   S$3218                   S$2698"]
)


def test_tall_card_name_still_grounds_its_price_but_not_the_neighbours():
    assert ungrounded_rows([row("Bizgram MPLC1", 3218)], STACKED_TALL_LAYOUT) == []
    assert ungrounded_rows([row("Bizgram MPCL2", 2698)], STACKED_TALL_LAYOUT) == []
    wrong = row("Bizgram MPLC1", 2698)
    assert ungrounded_rows([wrong], STACKED_TALL_LAYOUT) == [wrong]


SRP_LAYOUT = "\n".join(
    [
        "   ASUS VY249HGR FHD 1080P      ASUS ZenScreen MB169CK",
        "   120Hz 1MS FAST IPS GAMING    Type C portable monitor",
        "   MONITOR",
        "   SRP S$269 S$105              SRP S$239 S$169",
    ]
)


def test_name_wrapped_over_lines_grounds_the_srp_card_price():
    ok = row("ASUS VY249HGR FHD 1080P 120Hz 1MS FAST IPS GAMING MONITOR", 105)
    wrong = row("ASUS VY249HGR FHD 1080P 120Hz 1MS FAST IPS GAMING MONITOR", 169)
    assert ungrounded_rows([ok, wrong], SRP_LAYOUT) == [wrong]


CAPACITY_COLUMNS = "\n".join(
    [
        "   MICROSDHC CL10          EXTREME PRO",
        "   Ultra upto 100MB/s      V30 MICROSD",
        "     32GB  $  5.70           64GB  $  1 3.40",
        "     64GB  $  8 .10         128GB  $  2 3.90",
        "    128GB  $  13.50         256GB  $  3 8.80",
        "    256GB  $  22.00         512GB  $  7 5.90",
    ]
)


def column_row(product: str, variant: str, price: float) -> PriceRow:
    return PriceRow(product=product, variant=variant, price_sgd=price)


def test_capacity_column_rows_are_grounded_by_their_heading():
    rows = [
        column_row("MICROSDHC CL10 Ultra upto 100MB/s", "256GB", 22),
        column_row("EXTREME PRO V30 MICROSD", "512GB", 75.9),
        column_row("MICROSDHC CL10 Ultra upto 100MB/s", "64GB", 8.1),
    ]
    assert ungrounded_rows(rows, CAPACITY_COLUMNS) == []


@pytest.mark.parametrize(
    ("variant", "price"), [("128GB", 22), ("256GB", 38.8)], ids=["neighbour row", "other column"]
)
def test_capacity_column_rule_rejects_a_swapped_price(variant, price):
    row = column_row("MICROSDHC CL10 Ultra upto 100MB/s", variant, price)
    assert not SourceLayout(CAPACITY_COLUMNS).column_grounded(row)


GLUED_PANELS = "\n".join(
    [
        "  10  RM650i 650w Gold FM PSU 198 Pulse RX7700XT 12GB  655",
        "  11  HX750 750w Platinum FM PSU 258 Nitro RX7700XT 12GB  699",
    ]
)


def test_price_printed_right_after_the_full_name_grounds_the_row():
    rows = [PriceRow(product="RM650i 650w Gold FM PSU", price_sgd=198)]
    assert ungrounded_rows(rows, GLUED_PANELS) == []


def test_neighbour_price_does_not_follow_the_name():
    rows = [PriceRow(product="RM650i 650w Gold FM PSU", price_sgd=258)]
    assert not SourceLayout(GLUED_PANELS).named_price_grounded(rows[0])


def test_cpu_column_header_models_are_not_prices():
    layout = "ASUS   CPU> 12100 12400F 14100  14400\nBoard B760M    320    455"
    numbers = [block.owned_prices for block in SourceLayout(layout).blocks]
    assert 14100 not in sum(numbers, [])


def test_capacity_price_keeps_its_thousands():
    assert capacity_entries(["Samsung SSD PRO", "    1TB  $1,299"])[0][2] == 1299


def test_named_price_must_share_its_line_with_the_variant():
    layout = SourceLayout("Samsung SSD 990 PRO 365\nSamsung SSD 990 PRO 2TB 689")
    row = PriceRow(product="Samsung SSD 990 PRO", variant="2TB", price_sgd=365)
    assert not layout.named_price_grounded(row)


def test_named_price_reads_trailing_zeros():
    layout = SourceLayout("Acme Turbo Cooler 198.50")
    assert layout.named_price_grounded(PriceRow(product="Acme Turbo Cooler", price_sgd=198.5))
