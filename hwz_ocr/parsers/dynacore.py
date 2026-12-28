import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

from hwz_ocr.extract_text import (
    MIN_COLUMN_GAP,
    WORD_GAP_FACTOR,
    WORD_X_TOLERANCE,
    cluster_lines,
    drop_image_covered_words,
    median_char_width,
)
from hwz_ocr.schema import MAX_PRICE_SGD, MIN_PRICE_SGD, PriceRow

DEFAULT_FONT_SIZE = 6.0
CHAR_OVERLAP_LIMIT = 0.5
PRICE_TOKEN = re.compile(r"^(?:S?\$)?(\d{1,3}(?:,\d{3})+|\d{1,5})(\.\d{2})?$")
DASH_TOKEN = re.compile(r"^[-–—]+$")
PLACEHOLDER_WORDS = frozenset({"OFFER", "PROMO", "ASK", "#", "##", "CALL", "N/A", "NA"})
NUMERIC_WORD = re.compile(r"^[\d.,$#]+$")
LABEL_NOISE = re.compile(r"^\(?[\d.]+\s?GHZ\)?$|^\*+$", re.IGNORECASE)
CPU_MODEL = re.compile(r"\d{3,}")
CAPACITY_LABEL = re.compile(r"^\d+(?:\.\d+)?\s?(?:GB|TB|MB|G|T)$", re.IGNORECASE)
CAPACITY_OR_NUMBER = re.compile(r"^\d+(?:\.\d+)?\s?(?:GB|TB|MB|G|T)?$", re.IGNORECASE)
CPU = "cpu"
VARIANT = "variant"
MIN_MATRIX_VALUES = 4
HEADER_LINES = 8
DEFAULT_PITCH = 20.0
LABEL_REACH = 0.6
PHRASE_COLUMN_LIMIT = 2.5
PRICE_HEADER = "PRICE"
MIN_COLUMN_REACH = 14.0
COLUMN_REACH = 0.9
WIDE_GAP_FACTOR = 3.0
CURRENCY_WORDS = frozenset({"$", "S$"})
GLUED_PRICE = re.compile(r"^(.*[A-Za-z)\]])(\d{2,5})$")
BUNDLE_CATEGORY = "Motherboard + CPU Bundle"
BOARD_CATEGORY = "Motherboard"


def word_from_chars(chars: list[dict]) -> dict:
    return {
        "text": "".join(char["text"] for char in chars),
        "x0": min(char["x0"] for char in chars),
        "x1": max(char["x1"] for char in chars),
        "top": min(char["top"] for char in chars),
        "bottom": max(char["bottom"] for char in chars),
        "size": chars[0]["size"],
    }


def begins_new_piece(previous: dict, char: dict) -> bool:
    overlaps = char["x0"] < previous["x1"] - CHAR_OVERLAP_LIMIT
    return overlaps or char["size"] != previous["size"]


def split_overlapping_chars(word: dict) -> list[dict]:
    pieces: list[list[dict]] = [[]]
    for char in word["chars"]:
        previous = pieces[-1][-1] if pieces[-1] else None
        if previous is not None and begins_new_piece(previous, char):
            pieces.append([])
        pieces[-1].append(char)
    return [word_from_chars(chars) for chars in pieces]


def flow_words(page) -> list[dict]:
    raw_words = page.extract_words(
        x_tolerance=WORD_X_TOLERANCE, use_text_flow=True, return_chars=True
    )
    words = [piece for word in raw_words for piece in split_overlapping_chars(word)]
    words = drop_image_covered_words(words, page.images)
    for index, word in enumerate(words):
        word["order"] = index
    return words


def starts_new_run(previous: dict, word: dict) -> bool:
    if word["order"] != previous["order"] + 1 or word["x1"] <= previous["x0"]:
        return True
    return word["x0"] > previous["x1"] and not is_word_gap(previous, word)


def stream_runs(line: list[dict]) -> list[list[dict]]:
    runs: list[list[dict]] = []
    for word in sorted(line, key=lambda word: word["order"]):
        if runs and not starts_new_run(runs[-1][-1], word):
            runs[-1].append(word)
        else:
            runs.append([word])
    return sorted(runs, key=lambda run: run[0]["x0"])


def is_word_gap(previous: dict, current: dict) -> bool:
    font_size = max(previous.get("size", DEFAULT_FONT_SIZE), current.get("size", 1.0), 1.0)
    return 0 <= current["x0"] - previous["x1"] <= font_size * WORD_GAP_FACTOR


def render_flow_line(line: list[dict], char_width: float) -> str:
    text = ""
    previous = None
    for word in (word for run in stream_runs(line) for word in run):
        if previous is not None and is_word_gap(previous, word):
            text += " "
        elif previous is not None:
            text += " " * max(MIN_COLUMN_GAP, round(word["x0"] / char_width) - len(text))
        else:
            text += " " * round(word["x0"] / char_width)
        text += word["text"]
        previous = word
    return text.rstrip()


def flow_layout(page) -> str:
    words = flow_words(page)
    if not words:
        return ""
    char_width = median_char_width(words)
    return "\n".join(render_flow_line(line, char_width) for line in cluster_lines(words))


def logical_lines(words: list[dict]) -> list[list[dict]]:
    return [[word for run in stream_runs(line) for word in run] for line in cluster_lines(words)]


def parse_price(text: str) -> float | None:
    match = PRICE_TOKEN.match(text)
    if not match:
        return None
    value = float(match.group(1).replace(",", "") + (match.group(2) or ""))
    if MIN_PRICE_SGD <= value <= MAX_PRICE_SGD:
        return value
    return None


def is_placeholder(text: str) -> bool:
    return text.upper() in PLACEHOLDER_WORDS or DASH_TOKEN.match(text) is not None


def is_value(word: dict) -> bool:
    return parse_price(word["text"]) is not None or is_placeholder(word["text"])


def center(word: dict) -> float:
    return (word["x0"] + word["x1"]) / 2


def has_letters(words: list[dict]) -> bool:
    return sum(character.isalpha() for word in words for character in word["text"]) >= 3


def join_words(words: list[dict]) -> str:
    return " ".join(word["text"] for word in words)


def brand_of(product: str) -> str | None:
    first = product.split()[0]
    return first if first.isalpha() else None


@dataclass
class MatrixRow:
    line_index: int
    name: list[dict]
    values: list[dict]


@dataclass
class MatrixBlock:
    rows: list[MatrixRow] = field(default_factory=list)
    centers: list[float] = field(default_factory=list)

    @property
    def pitch(self) -> float:
        return column_pitch(self.centers)

    @property
    def left(self) -> float:
        return self.centers[0] - self.pitch / 2

    @property
    def right(self) -> float:
        return self.centers[-1] + self.pitch / 2


def starts_value(line: list[dict], index: int) -> bool:
    word = line[index]
    if not is_value(word):
        return False
    previous = line[index - 1] if index > 0 else None
    glued = previous is not None and not is_value(previous) and is_word_gap(previous, word)
    return not glued


def first_value_run(line: list[dict]) -> tuple[int, int] | None:
    start = None
    for index in range(len(line) + 1):
        if index < len(line) and (
            starts_value(line, index) or (start is not None and is_value(line[index]))
        ):
            start = index if start is None else start
            continue
        if start is not None and index - start >= MIN_MATRIX_VALUES:
            return start, index
        start = None
    return None


def name_before(line: list[dict], start: int) -> list[dict]:
    name: list[dict] = []
    for index in range(start - 1, -1, -1):
        if starts_value(line, index):
            break
        name.insert(0, line[index])
    return name


def matrix_row(line_index: int, line: list[dict]) -> MatrixRow | None:
    run = first_value_run(line)
    if run is None:
        return None
    name = name_before(line, run[0])
    if not has_letters(name):
        return None
    return MatrixRow(line_index, name, line[run[0] : run[1]])


def overlaps_span(words: list[dict], left: float, right: float) -> bool:
    return any(word["x1"] > left and word["x0"] < right for word in words)


def value_centers(row: MatrixRow) -> list[float]:
    return [center(word) for word in row.values]


def continues_block(rows: list[MatrixRow], row: MatrixRow, lines: list[list[dict]]) -> bool:
    previous = rows[-1]
    pitch = column_pitch(value_centers(previous))
    if abs(center(row.values[0]) - center(previous.values[0])) > pitch / 2:
        return False
    left, right = previous.values[0]["x0"], previous.values[-1]["x1"]
    between = lines[previous.line_index + 1 : row.line_index]
    return not any(overlaps_span(line, left, right) for line in between)


def block_centers(rows: list[MatrixRow]) -> list[float]:
    width = statistics.mode(len(row.values) for row in rows)
    columns = zip(*(row.values for row in rows if len(row.values) == width))
    return [statistics.median(center(word) for word in column) for column in columns]


def matrix_blocks(lines: list[list[dict]]) -> list[MatrixBlock]:
    groups: list[list[MatrixRow]] = []
    for line_index, line in enumerate(lines):
        row = matrix_row(line_index, line)
        if row is None:
            continue
        if groups and continues_block(groups[-1], row, lines):
            groups[-1].append(row)
        else:
            groups.append([row])
    return [MatrixBlock(rows=rows, centers=block_centers(rows)) for rows in groups]


def column_pitch(centers: list[float]) -> float:
    gaps = [right - left for left, right in zip(centers, centers[1:])]
    return min(gaps) if gaps else DEFAULT_PITCH


def nearest_column(word: dict, centers: list[float]) -> int | None:
    distances = [abs(center(word) - column) for column in centers]
    index = distances.index(min(distances))
    neighbours = [centers[i] for i in (index - 1, index + 1) if 0 <= i < len(centers)]
    gaps = [abs(centers[index] - other) for other in neighbours]
    reach = min(gaps) if gaps else DEFAULT_PITCH
    return index if distances[index] <= reach * LABEL_REACH else None


def aligned_cells(row: MatrixRow, centers: list[float]) -> dict[int, dict]:
    cells: dict[int, dict] = {}
    for word in row.values:
        index = nearest_column(word, centers)
        if index is not None and index not in cells:
            cells[index] = word
    return cells


def is_numeric_line(words: list[dict]) -> bool:
    return all(NUMERIC_WORD.match(word["text"]) for word in words)


def phrases(words: list[dict]) -> list[list[dict]]:
    grouped: list[list[dict]] = []
    for word in sorted(words, key=lambda word: word["x0"]):
        if grouped and is_word_gap(grouped[-1][-1], word):
            grouped[-1].append(word)
        else:
            grouped.append([word])
    return grouped


def label_words(line: list[dict], block: MatrixBlock) -> list[dict]:
    in_span = [word for word in line if block.left <= center(word) <= block.right]
    if not in_span or is_numeric_line(in_span):
        return []
    limit = block.pitch * PHRASE_COLUMN_LIMIT
    short = [phrase for phrase in phrases(in_span) if phrase[-1]["x1"] - phrase[0]["x0"] <= limit]
    return [word for phrase in short for word in phrase]


def header_words(block: MatrixBlock, lines: list[list[dict]], first_line: int) -> list[dict]:
    top_line = block.rows[0].line_index
    start = max(first_line, top_line - HEADER_LINES)
    return [word for line in lines[start:top_line] for word in label_words(line, block)]


def clean_label(words: list[dict]) -> str:
    ordered = sorted(words, key=lambda word: (round(word["top"]), word["x0"]))
    label = ""
    for word in ordered:
        if LABEL_NOISE.match(word["text"]):
            continue
        separator = "" if not label or label.endswith("-") else " "
        label += separator + word["text"]
    return label


def column_labels(block: MatrixBlock, words: list[dict]) -> list[str]:
    grouped: list[list[dict]] = [[] for _ in block.centers]
    for word in words:
        index = nearest_column(word, block.centers)
        if index is not None:
            grouped[index].append(word)
    return [clean_label(group) for group in grouped]


def is_capacity_block(labels: list[str]) -> bool:
    filled = [label for label in labels if label]
    capacities = [label for label in filled if CAPACITY_LABEL.match(label)]
    return bool(capacities) and len(capacities) * 2 >= len(filled)


def label_kinds(labels: list[str]) -> list[str | None]:
    if is_capacity_block(labels):
        return [VARIANT if CAPACITY_OR_NUMBER.match(label) else None for label in labels]
    return [CPU if CPU_MODEL.search(label) else None for label in labels]


def board_row(product: str, price: float) -> PriceRow:
    return PriceRow(
        category=BOARD_CATEGORY, brand=brand_of(product), product=product, price_sgd=price
    )


def bundle_row(product: str, cpu: str, price: float) -> PriceRow:
    return PriceRow(
        category=BUNDLE_CATEGORY,
        brand=brand_of(product),
        product=product,
        bundle_cpu=cpu,
        price_sgd=price,
    )


def variant_row(product: str, variant: str, price: float) -> PriceRow:
    return PriceRow(brand=brand_of(product), product=product, variant=variant, price_sgd=price)


def matrix_cell_row(
    product: str, index: int, price: float, label: str, kind: str | None, kinds: list[str | None]
) -> PriceRow | None:
    if kind == CPU:
        return bundle_row(product, label, price)
    if kind == VARIANT:
        return variant_row(product, label, price)
    if index == 0 and CPU in kinds:
        return board_row(product, price)
    return None


def matrix_cell_rows(
    product: str, cells: dict[int, dict], labels: list[str], kinds: list[str | None]
) -> list[PriceRow]:
    rows = []
    for index, word in sorted(cells.items()):
        price = parse_price(word["text"])
        if price is None:
            continue
        row = matrix_cell_row(product, index, price, labels[index], kinds[index], kinds)
        rows.extend([row] if row is not None else [])
    return rows


def parse_matrices(lines: list[list[dict]]) -> tuple[list[PriceRow], set[int]]:
    rows: list[PriceRow] = []
    consumed: set[int] = set()
    first_line = 0
    for block in matrix_blocks(lines):
        labels = column_labels(block, header_words(block, lines, first_line))
        kinds = label_kinds(labels)
        first_line = block.rows[-1].line_index + 1
        if not any(kinds):
            continue
        for row in block.rows:
            cells = aligned_cells(row, block.centers)
            rows.extend(matrix_cell_rows(join_words(row.name), cells, labels, kinds))
            consumed.update(id(word) for word in [*row.name, *cells.values()])
    return rows, consumed


@dataclass(frozen=True)
class PriceColumn:
    line_index: int
    left: float
    right: float
    category: str | None

    @property
    def middle(self) -> float:
        return (self.left + self.right) / 2

    def holds(self, word: dict) -> bool:
        return self.left <= center(word) <= self.right


def is_price_header(word: dict) -> bool:
    return word["text"].upper() == PRICE_HEADER


def category_words(words: list[dict]) -> list[dict]:
    collected: list[dict] = []
    for word in words:
        if is_value(word) or is_price_header(word):
            break
        collected.append(word)
    return collected


def header_category(line: list[dict], header_index: int) -> str | None:
    before = category_words(line[header_index - 1 :: -1] if header_index else [])
    words = list(reversed(before)) or category_words(line[header_index + 1 :])
    return join_words(words) or None


def price_column(line_index: int, line: list[dict], header_index: int) -> PriceColumn:
    header = line[header_index]
    reach = max(header["x1"] - header["x0"], MIN_COLUMN_REACH) * COLUMN_REACH
    middle = center(header)
    category = header_category(line, header_index)
    return PriceColumn(line_index, middle - reach, middle + reach, category)


def update_columns(
    columns: list[PriceColumn], line_index: int, line: list[dict]
) -> list[PriceColumn]:
    for index, word in enumerate(line):
        if not is_price_header(word):
            continue
        added = price_column(line_index, line, index)
        columns = [
            column for column in columns if column.right < added.left or column.left > added.right
        ]
        columns.append(added)
    return columns


def column_holding(columns: list[PriceColumn], word: dict) -> PriceColumn | None:
    return next((column for column in columns if column.holds(word)), None)


def crosses_column(
    columns: list[PriceColumn], previous: dict | None, word: dict, own: PriceColumn | None
) -> bool:
    if previous is None or is_word_gap(previous, word):
        return False
    return any(
        column is not own and previous["x1"] < column.middle < word["x0"] for column in columns
    )


def split_glued_price(line: list[dict], index: int, columns: list[PriceColumn]) -> list[dict]:
    word = line[index]
    match = GLUED_PRICE.match(word["text"])
    if match is None or glued_to_next(line, index):
        return [word]
    char_width = (word["x1"] - word["x0"]) / len(word["text"])
    split_x = word["x1"] - char_width * len(match.group(2))
    name = {**word, "text": match.group(1), "x1": split_x}
    price = {**word, "text": match.group(2), "x0": split_x}
    column = column_holding(columns, price)
    if column is None or word["x0"] >= column.left:
        return [word]
    return [name, price]


def is_wide_gap(previous: dict | None, word: dict) -> bool:
    if previous is None:
        return False
    return word["x0"] - previous["x1"] > word["size"] * WIDE_GAP_FACTOR


def is_stray_letter(line: list[dict], index: int) -> bool:
    word = line[index]
    if len(word["text"]) != 1 or not word["text"].isalpha():
        return False
    before = line[index - 1] if index > 0 else None
    after = line[index + 1] if index + 1 < len(line) else None
    tight_before = before is not None and is_word_gap(before, word)
    tight_after = after is not None and is_word_gap(word, after)
    return not tight_before and not tight_after


def glued_to_next(line: list[dict], index: int) -> bool:
    return index + 1 < len(line) and is_word_gap(line[index], line[index + 1])


def follows_currency(line: list[dict], index: int) -> bool:
    return index > 0 and line[index - 1]["text"] in CURRENCY_WORDS


def is_unplaced_price(line: list[dict], index: int) -> bool:
    return follows_currency(line, index) and is_value(line[index])


def is_spec_line(name: list[dict]) -> bool:
    return name[0]["text"].endswith(":")


def list_row(name: list[dict], price: float, column: PriceColumn) -> PriceRow | None:
    if not has_letters(name) or is_spec_line(name):
        return None
    product = join_words(name)
    return PriceRow(
        category=column.category, brand=brand_of(product), product=product, price_sgd=price
    )


def starts_new_name(
    columns: list[PriceColumn], previous: dict | None, word: dict, own: PriceColumn | None
) -> bool:
    text_after_gap = own is None and is_wide_gap(previous, word)
    return text_after_gap or crosses_column(columns, previous, word, own)


def parse_list_line(line: list[dict], columns: list[PriceColumn]) -> list[PriceRow]:
    line = [
        piece for index in range(len(line)) for piece in split_glued_price(line, index, columns)
    ]
    rows: list[PriceRow] = []
    name: list[dict] = []
    previous = None
    for index, word in enumerate(line):
        if is_stray_letter(line, index) or word["text"] in CURRENCY_WORDS:
            continue
        column = column_holding(columns, word)
        is_price_cell = column is not None and is_value(word) and not glued_to_next(line, index)
        if starts_new_name(columns, previous, word, column if is_price_cell else None):
            name = []
        if is_price_cell:
            price = parse_price(word["text"])
            row = list_row(name, price, column) if price is not None else None
            rows.extend([row] if row is not None else [])
            name = []
        elif is_price_header(word) or is_unplaced_price(line, index):
            name = []
        else:
            name.append(word)
        previous = word
    return rows


def parse_lists(lines: list[list[dict]], consumed: set[int]) -> list[PriceRow]:
    rows: list[PriceRow] = []
    columns: list[PriceColumn] = []
    for line_index, line in enumerate(lines):
        remaining = [word for word in line if id(word) not in consumed]
        rows.extend(parse_list_line(remaining, columns))
        columns = update_columns(columns, line_index, remaining)
    return rows


def unique_rows(rows: list[PriceRow]) -> list[PriceRow]:
    seen: set[tuple] = set()
    unique = []
    for row in rows:
        key = tuple(row.model_dump().values())
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def parse_words(words: list[dict]) -> list[PriceRow]:
    lines = logical_lines(words)
    matrix_rows, consumed = parse_matrices(lines)
    return unique_rows(matrix_rows + parse_lists(lines, consumed))


def parse_page(page) -> list[PriceRow]:
    return parse_words(flow_words(page))


def parse_pdf_page(pdf_path: Path, page_number: int) -> list[PriceRow]:
    with pdfplumber.open(pdf_path) as pdf:
        return parse_page(pdf.pages[page_number - 1])
