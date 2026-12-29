from hwz_ocr.parsers.bizgram import Line, Word
from hwz_ocr.parsers.bizgram_tables import parse_tables


def line(top, *cells, header=False):
    words = [Word(text, x - 3, x + 3, top, header) for text, x in cells]
    return Line(top, words)


def rows_of(lines):
    rows, _ = parse_tables(lines)
    return [(row.product, row.bundle_cpu or row.variant, row.price_sgd) for row in rows]


def test_grid_prices_take_their_column_processor():
    lines = [
        line(10, ("225F", 90), ("235", 105), ("265K", 120), ("285K", 135), header=True),
        line(
            20, ("Board", 10), ("($100)", 60), ("200", 90), ("-", 105), ("300", 120), ("400", 135)
        ),
    ]

    assert rows_of(lines) == [
        ("Board", None, 100),
        ("Board", "225F", 200),
        ("Board", "265K", 300),
        ("Board", "285K", 400),
    ]


def test_grid_without_column_heading_gives_no_rows():
    lines = [
        line(
            20, ("Board", 10), ("($100)", 60), ("200", 90), ("250", 105), ("300", 120), ("400", 135)
        ),
    ]

    assert rows_of(lines) == []


def test_capacity_table_keeps_a_blank_column_blank():
    lines = [
        line(10, ("Drives", 65), ("1TB", 90), ("2TB", 105), ("4TB", 120), header=True),
        line(20, ("Purple", 65), ("50", 90), ("-", 105), ("90", 120)),
    ]

    assert rows_of(lines) == [("Purple", "1TB", 50), ("Purple", "4TB", 90)]


def test_capacity_table_drops_a_price_from_an_unlabelled_column_from_the_name():
    lines = [
        line(10, ("Memory", 65), ("8G", 90), ("16G", 105), ("32G", 120), header=True),
        line(20, ("Kit", 65), ("48", 75), ("88", 90), ("158", 105), ("245", 120)),
    ]

    assert rows_of(lines) == [("Kit", "8G", 88), ("Kit", "16G", 158), ("Kit", "32G", 245)]
