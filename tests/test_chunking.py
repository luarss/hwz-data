from hwz_ocr.chunking import chunk_dense_layout, chunk_matrix_layout

TITLE = "BIZGRAM ASIA PTE LTD Price for Bundles Only"
AMD_HEADER = "AMD Motherboard   9600X  9700X  9950X  7800X3D"
AMD_PRICES = "                  $376   $547   $1,015  $575"
INTEL_HEADER = "Intel Motherboard   14100F  14400F  14600K  14700K"
INTEL_PRICES = "                    $133   $243   $361   $486"


def board_line(index: int) -> str:
    return f"Board {index} ($200)   {500 + index}  {600 + index}  {700 + index}  {800 + index}"


def matrix_page(amd_rows: int, intel_rows: int) -> str:
    lines = [TITLE, "", AMD_HEADER, AMD_PRICES]
    lines += [board_line(index) for index in range(amd_rows)]
    lines += ["", INTEL_HEADER, INTEL_PRICES]
    lines += [board_line(100 + index) for index in range(intel_rows)]
    return "\n".join(lines)


def test_page_without_cpu_price_lines_is_one_chunk():
    text = "Fuwell\nRM750e 149\nRM850e 169"
    assert chunk_matrix_layout(text) == [text]


def test_small_single_section_page_is_one_chunk():
    text = "\n".join([TITLE, AMD_HEADER, AMD_PRICES, board_line(0)])
    assert chunk_matrix_layout(text) == [text]


def test_every_chunk_repeats_title_and_its_section_header():
    chunks = chunk_matrix_layout(matrix_page(amd_rows=5, intel_rows=3), max_data_lines=2)
    assert len(chunks) == 5
    for chunk in chunks:
        assert chunk.splitlines()[0] == TITLE
    assert [chunk.splitlines()[1] for chunk in chunks] == [AMD_HEADER] * 3 + [INTEL_HEADER] * 2
    assert all(chunk.splitlines()[2].strip().startswith("$") for chunk in chunks)


def test_every_data_line_lands_in_exactly_one_chunk():
    chunks = chunk_matrix_layout(matrix_page(amd_rows=7, intel_rows=4), max_data_lines=3)
    data_lines = [
        line for chunk in chunks for line in chunk.splitlines() if line.startswith("Board")
    ]
    expected = [board_line(index) for index in range(7)] + [
        board_line(100 + index) for index in range(4)
    ]
    assert data_lines == expected


def test_header_without_cpu_price_line_still_starts_a_section():
    text = "\n".join([TITLE, AMD_HEADER] + [board_line(index) for index in range(4)])
    chunks = chunk_matrix_layout(text, max_data_lines=2)
    assert [chunk.splitlines()[:2] for chunk in chunks] == [[TITLE, AMD_HEADER]] * 2


def test_board_names_with_one_model_number_are_not_headers():
    text = "\n".join([TITLE, AMD_HEADER, "ASUS ROG X870E Hero ($1030)  1366  1524  1977  1737"] * 2)
    assert all("X870E" not in chunk.splitlines()[1] for chunk in chunk_matrix_layout(text, 1))


def test_hidden_text_line_between_header_and_prices_is_kept():
    hidden = "CMW-0A2        CMW-0A3"
    text = "\n".join([TITLE, AMD_HEADER, hidden, AMD_PRICES] + [board_line(i) for i in range(4)])
    chunks = chunk_matrix_layout(text, max_data_lines=2)
    assert len(chunks) == 2
    assert all(chunk.splitlines()[1:4] == [AMD_HEADER, hidden, AMD_PRICES] for chunk in chunks)


def dense_line(index: int) -> str:
    return f"Board {index}   " + "  ".join(str(300 + index + step) for step in range(10))


def price_count(text: str) -> int:
    return sum(1 for token in text.split() if token.isdigit() and len(token) == 3)


def dense_page(rows: int) -> str:
    return "\n".join(["DYNACORE PRICE LIST", "CPU A  CPU B  CPU C", *map(dense_line, range(rows))])


def test_small_dense_page_is_one_chunk():
    text = dense_page(5)
    assert chunk_dense_layout(text, price_count) == [text]


def test_dense_page_splits_under_budget_and_repeats_header():
    chunks = chunk_dense_layout(dense_page(60), price_count, max_tokens=100)
    assert len(chunks) == 6
    for chunk in chunks:
        assert chunk.splitlines()[:2] == ["DYNACORE PRICE LIST", "CPU A  CPU B  CPU C"]
        assert price_count(chunk) <= 100
    data = [line for chunk in chunks for line in chunk.splitlines()[2:]]
    assert data == [dense_line(index) for index in range(60)]
