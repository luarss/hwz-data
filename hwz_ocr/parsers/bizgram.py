import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import pdfplumber

from hwz_ocr.parsers.bizgram_tables import parse_tables
from hwz_ocr.qa import count_numeric_tokens
from hwz_ocr.schema import (
    MAX_PRICE_SGD,
    MIN_PRICE_SGD,
    ExtractionMethod,
    ManifestEntry,
    PageResult,
    PriceRow,
)

VENDOR = "bizgram"
WORD_X_TOLERANCE = 1.5
WORD_ATTRIBUTES = ["size", "non_stroking_color"]
NUMBER = r"(?P<number>\d{1,3}(?:,\d{3})+|\d+)(?P<cents>\.\d{1,2})?"
LEADER_PRICE = re.compile(rf"^(?P<name>.*?)(?:\.{{2,}}|…+|^\.)\s*\$?{NUMBER}\*?$")
DOLLAR_PRICE = re.compile(rf"^\${NUMBER}\*?$")
BARE_PRICE = re.compile(rf"^{NUMBER}\*?$")
LEADER = re.compile(r"\.{2,}|…+")
LEADER_ONLY = re.compile(r"^(?:\.{2,}|…+)$")
BARCODE = re.compile(r"\b(?:UPC\s*)?\d{12,13}\b")
TRAILING_WARRANTY = re.compile(
    r"\s*\b(?P<warranty>\d+\s*(?:years?|yrs?|months?|mths?)|no warranty)\s*$", re.IGNORECASE
)
MIN_BARE_PRICE = 10
TOUCHING_GAP = 0.5
SPLIT_RESOLUTION = re.compile(r"^(?P<resolution>.*\dMP)(?P<digit>[1-9])$")
SHORT_CENTS_PRICE = re.compile(r"^\d{2}\.\d{2}$")
CURRENCY_WORD = re.compile(r"\b(?:SGD|S\$)(?=\s|$)")
SPEC_WORD = re.compile(
    r"^(?:win|windows|gen|layer|usb|ddr\d?|rtx|gtx|rx|i[3579]|ultra|series|type|v|version|pcie"
    r"|cat|x|ver|wifi|wi-fi|no\.?|model|ryzen|core|office|m\.2)$",
    re.IGNORECASE,
)
CARD_PRICE = re.compile(rf"^S\${NUMBER}$")
CARD_HALF_WIDTH = 70.0
CARD_NAME_LINES = 1.6
CARD_GROUP_GAP = 15.0
CARD_CENTER_TOLERANCE = 8.0
CARD_ALIGNED_TOLERANCE = 1.0
CARD_TITLE_MAX_WORDS = 6
MIN_CARDS_PER_ROW = 2
RUN_CELL = re.compile(r"^(?:\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?\*?|-)$")
MIN_RUN_CELLS = 3
SEGMENT_GAP = 6.0
LINE_TOLERANCE = 2.0
EDGE_TOLERANCE = 3.0
MIN_EDGE_PRICES = 3
WHITE_LEVEL = 0.9
BLOCK_GAP_LINES = 2.5
SINGLE_LINE_RATIO = 0.5


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    x1: float
    top: float
    is_header: bool = False

    @property
    def center(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass(frozen=True)
class Price:
    value: float
    name_part: str


@dataclass
class Line:
    top: float
    words: list[Word]

    @property
    def is_header(self) -> bool:
        return all(word.is_header for word in self.words)


@dataclass
class ColumnState:
    category: str | None = None
    pending: list[str] = field(default_factory=list)
    last_top: float | None = None
    open_leader: bool = False


def is_white(color) -> bool:
    if color is None:
        return False
    values = list(color) if isinstance(color, (list, tuple)) else [color]
    if not values or not all(isinstance(value, (int, float)) for value in values):
        return False
    if len(values) == 4:
        return all(value <= 1 - WHITE_LEVEL for value in values)
    return all(value >= WHITE_LEVEL for value in values)


def to_word(raw: dict) -> Word:
    return Word(
        text=raw["text"],
        x0=raw["x0"],
        x1=raw["x1"],
        top=raw["top"],
        is_header=is_white(raw.get("non_stroking_color")),
    )


def group_lines(words: list[Word]) -> list[Line]:
    lines: list[Line] = []
    for word in sorted(words, key=lambda item: item.top):
        if lines and word.top - lines[-1].top <= LINE_TOLERANCE:
            lines[-1].words.append(word)
        else:
            lines.append(Line(top=word.top, words=[word]))
    for line in lines:
        line.words.sort(key=lambda item: item.x0)
    return lines


def price_value(match: re.Match) -> float | None:
    value = float(match.group("number").replace(",", "") + (match.group("cents") or ""))
    if MIN_PRICE_SGD <= value <= MAX_PRICE_SGD:
        return value
    return None


def marked_price(word: Word, previous: Word | None) -> Price | None:
    leader = LEADER_PRICE.match(word.text)
    if leader:
        value = price_value(leader)
        return Price(value, leader.group("name")) if value is not None else None
    dollar = DOLLAR_PRICE.match(word.text)
    bare = BARE_PRICE.match(word.text)
    match = dollar or (bare if previous and LEADER_ONLY.match(previous.text) else None)
    if match is None:
        return None
    value = price_value(match)
    return Price(value, "") if value is not None else None


def column_edges(lines: list[Line]) -> list[float]:
    ends = sorted(
        word.x1
        for line in lines
        for previous, word in zip([None] + line.words, line.words)
        if marked_price(word, previous)
    )
    clusters: list[list[float]] = []
    for end in ends:
        if clusters and end - clusters[-1][-1] <= EDGE_TOLERANCE:
            clusters[-1].append(end)
        else:
            clusters.append([end])
    return [max(cluster) for cluster in clusters if len(cluster) >= MIN_EDGE_PRICES]


def column_index(word: Word, edges: list[float]) -> int | None:
    for index, edge in enumerate(edges):
        if word.center <= edge + EDGE_TOLERANCE:
            return index
    return None


def split_columns(lines: list[Line], edges: list[float]) -> list[list[Line]]:
    columns: list[list[Line]] = [[] for _ in edges]
    for line in lines:
        pieces: dict[int, list[Word]] = {}
        for word in line.words:
            index = column_index(word, edges)
            if index is not None:
                pieces.setdefault(index, []).append(word)
        for index, words in pieces.items():
            columns[index].append(Line(top=line.top, words=words))
    return columns


def line_price(line: Line, edge: float) -> Price | None:
    last = line.words[-1]
    previous = line.words[-2] if len(line.words) > 1 else None
    price = marked_price(last, previous)
    if price is not None:
        return price
    bare = BARE_PRICE.match(last.text)
    if bare is None or edge - last.x1 > EDGE_TOLERANCE:
        return None
    if previous is not None and SPEC_WORD.match(previous.text):
        return None
    value = price_value(bare)
    if value is None or value < MIN_BARE_PRICE:
        return None
    return Price(value, "")


def clean_name(parts: list[str]) -> str:
    return " ".join(LEADER.sub(" ", " ".join(parts)).split())


def split_warranty(text: str) -> tuple[str, str | None]:
    cleaned = " ".join(CURRENCY_WORD.sub(" ", BARCODE.sub(" ", text)).split())
    match = TRAILING_WARRANTY.search(cleaned)
    if match is None:
        return cleaned, None
    return cleaned[: match.start()], match.group("warranty")


def build_row(
    category: str | None, pending: list[str], price_line: str, price: float
) -> PriceRow | None:
    remainder, warranty = split_warranty(price_line)
    description = clean_name(pending)
    product = description or remainder
    variant = remainder if description else None
    if not product:
        return None
    return PriceRow(
        category=category, product=product, variant=variant, warranty=warranty, price_sgd=price
    )


def lone_price(line: Line, state: ColumnState) -> Price | None:
    if len(line.words) != 1 or not state.pending:
        return None
    match = BARE_PRICE.match(line.words[0].text)
    value = price_value(match) if match else None
    if value is None or value < MIN_BARE_PRICE:
        return None
    return Price(value, "")


def line_name(line: Line, price: Price) -> list[str]:
    texts = [word.text for word in line.words[:-1] if not LEADER_ONLY.match(word.text)]
    if price.name_part:
        texts.append(price.name_part)
    return texts


def uses_single_line_items(column: list[Line], edge: float) -> bool:
    priced = 0
    after_unpriced = 0
    previous_priced = True
    for line in column:
        if line.is_header:
            previous_priced = True
            continue
        has_price = line_price(line, edge) is not None
        if has_price:
            priced += 1
            after_unpriced += 0 if previous_priced else 1
        previous_priced = has_price
    return priced > 0 and after_unpriced / priced < SINGLE_LINE_RATIO


def starts_new_block(state: ColumnState, line: Line, pitch: float) -> bool:
    return state.last_top is not None and line.top - state.last_top > pitch * BLOCK_GAP_LINES


def header_segments(column: list[Line]) -> list[list[Line]]:
    segments: list[list[Line]] = [[]]
    for line in column:
        if line.is_header and segments[-1]:
            segments.append([])
        segments[-1].append(line)
    return segments


def column_rows(column: list[Line], edge: float) -> list[PriceRow]:
    pitch = line_pitch(column)
    state = ColumnState()
    rows: list[PriceRow] = []
    for segment in header_segments(column):
        rows.extend(segment_rows(segment, edge, pitch, state))
    return rows


def segment_rows(
    segment: list[Line], edge: float, pitch: float, state: ColumnState
) -> list[PriceRow]:
    single_line = uses_single_line_items(segment, edge)
    rows: list[PriceRow] = []
    for line in segment:
        if starts_new_block(state, line, pitch):
            state.pending = []
        state.last_top = line.top
        if line.is_header:
            state.category = clean_name([word.text for word in line.words])
            state.pending = []
            continue
        price = line_price(line, edge) or lone_price(line, state)
        if state.open_leader and (price is None or line_name(line, price)):
            state.pending = []
        state.open_leader = False
        if price is None:
            state.pending.append(clean_name([word.text for word in line.words]))
            state.open_leader = bool(LEADER_ONLY.match(line.words[-1].text))
            continue
        price_line = clean_name(line_name(line, price))
        if single_line and price_line and state.pending:
            state.category = clean_name(state.pending)
            state.pending = []
        row = build_row(state.category, state.pending, price_line, price.value)
        state.pending = []
        if row is not None:
            rows.append(row)
    return rows


def line_pitch(lines: list[Line]) -> float:
    gaps = sorted(b.top - a.top for a, b in zip(lines, lines[1:]) if b.top > a.top)
    return gaps[len(gaps) // 2] if gaps else 1.0


@dataclass(frozen=True)
class CardTitle:
    center: float
    top: float
    category: str
    name: str


def word_groups(line: Line) -> list[list[Word]]:
    groups: list[list[Word]] = []
    for word in line.words:
        if groups and word.x0 - groups[-1][-1].x1 <= CARD_GROUP_GAP:
            groups[-1].append(word)
        else:
            groups.append([word])
    return groups


def group_center(group: list[Word]) -> float:
    return (group[0].x0 + group[-1].x1) / 2


def group_text(group: list[Word]) -> str:
    return " ".join(word.text for word in group)


def is_title_group(group: list[Word]) -> bool:
    return len(group) <= CARD_TITLE_MAX_WORDS and not any(
        RUN_CELL.match(word.text) or CARD_PRICE.match(word.text) for word in group
    )


def is_title_pair(upper: list[Word], lower: list[Word]) -> bool:
    return (
        is_title_group(upper)
        and is_title_group(lower)
        and abs(group_center(upper) - group_center(lower)) <= CARD_CENTER_TOLERANCE
    )


def paired_groups(upper: Line, lower: Line) -> list[tuple[list[Word], list[Word]]]:
    upper_groups, lower_groups = word_groups(upper), word_groups(lower)
    if len(upper_groups) != len(lower_groups):
        return []
    pairs = [pair for pair in zip(upper_groups, lower_groups) if is_title_pair(*pair)]
    shifted = sum(
        1 for first, second in pairs if abs(first[0].x0 - second[0].x0) > CARD_ALIGNED_TOLERANCE
    )
    if len(pairs) < MIN_CARDS_PER_ROW or shifted * 2 <= len(pairs):
        return []
    return pairs


def card_titles(lines: list[Line]) -> list[CardTitle]:
    pitch = line_pitch(lines)
    titles = []
    for upper, lower in zip(lines, lines[1:]):
        if lower.top - upper.top > pitch * CARD_NAME_LINES:
            continue
        for first, second in paired_groups(upper, lower):
            category = group_text(first)
            name = f"{category} {group_text(second)}"
            titles.append(CardTitle(group_center(first), upper.top, category, name))
    return titles


def belongs_to_card(word: Word, title: CardTitle) -> bool:
    return word.top > title.top and 0 <= title.center - word.x0 <= CARD_HALF_WIDTH


def card_price(title: CardTitle, prices: list[Word], titles: list[CardTitle]) -> Word | None:
    below = sorted((word for word in prices if belongs_to_card(word, title)), key=lambda w: w.top)
    if not below:
        return None
    nearest = below[0]
    blocked = any(
        other.top > title.top and other.top < nearest.top and belongs_to_card(nearest, other)
        for other in titles
        if other is not title
    )
    return None if blocked else nearest


def card_words(lines: list[Line], title: CardTitle, price_word: Word) -> set[int]:
    return {
        id(word)
        for line in lines
        if title.top <= line.top <= price_word.top
        for word in line.words
        if abs(word.center - title.center) <= CARD_HALF_WIDTH
    }


def card_rows(lines: list[Line]) -> tuple[list[PriceRow], set[int]]:
    prices = [word for line in lines for word in line.words if CARD_PRICE.match(word.text)]
    titles = card_titles(lines)
    rows = []
    consumed: set[int] = set()
    for title in titles:
        price_word = card_price(title, prices, titles)
        value = price_value(CARD_PRICE.match(price_word.text)) if price_word else None
        if value is not None:
            rows.append(PriceRow(category=title.category, product=title.name, price_sgd=value))
            consumed |= card_words(lines, title, price_word)
    return rows, consumed


def without_words(lines: list[Line], removed: set[int]) -> list[Line]:
    kept = []
    for line in lines:
        words = [word for word in line.words if id(word) not in removed]
        if words:
            kept.append(Line(top=line.top, words=words))
    return kept


def number_runs(words: list[Word]) -> list[tuple[int, int]]:
    runs = []
    start = None
    for index, word in enumerate(words + [Word("", 0, 0, 0)]):
        if RUN_CELL.match(word.text):
            start = index if start is None else start
            continue
        if start is not None and index - start >= MIN_RUN_CELLS:
            runs.append((start, index))
        start = None
    return runs


def segment_start(words: list[Word], run_start: int) -> int:
    index = run_start
    while index > 0:
        previous = words[index - 1]
        before = words[index - 2] if index > 1 else None
        if marked_price(previous, before) or words[index].x0 - previous.x1 > SEGMENT_GAP:
            break
        index -= 1
    return index


def matrix_segments(line: Line) -> list[list[Word]]:
    return [
        line.words[segment_start(line.words, start) : end] for start, end in number_runs(line.words)
    ]


def matrix_words(lines: list[Line]) -> set[int]:
    return {id(word) for line in lines for segment in matrix_segments(line) for word in segment}


def rejoin_split_price(line: Line) -> Line:
    words = list(line.words)
    for index, (previous, word) in enumerate(zip(words, words[1:])):
        split = SPLIT_RESOLUTION.match(previous.text)
        touching = word.x0 - previous.x1 <= TOUCHING_GAP
        if split and touching and SHORT_CENTS_PRICE.match(word.text):
            words[index] = replace(previous, text=split.group("resolution"))
            words[index + 1] = replace(word, text=split.group("digit") + word.text)
    return Line(line.top, words)


def parse_words(raw_words: list[dict]) -> list[PriceRow]:
    lines = group_lines([to_word(raw) for raw in raw_words if raw["text"].strip()])
    lines = [rejoin_split_price(line) for line in lines]
    rows, consumed = card_rows(lines)
    table_rows, table_words = parse_tables(without_words(lines, consumed))
    rows.extend(table_rows)
    consumed |= table_words
    list_lines = without_words(lines, consumed | matrix_words(lines))
    edges = column_edges(list_lines)
    for column, edge in zip(split_columns(list_lines, edges), edges):
        rows.extend(column_rows(column, edge))
    return rows


def column_layout_text(raw_words: list[dict]) -> str | None:
    lines = group_lines([to_word(raw) for raw in raw_words if raw["text"].strip()])
    lines = [rejoin_split_price(line) for line in lines]
    edges = column_edges(lines)
    card_page_rows, _ = card_rows(lines)
    if not edges or card_page_rows or matrix_words(lines):
        return None
    columns = split_columns(lines, [*edges, float("inf")])
    return "\n\n".join(
        "\n".join(" ".join(word.text for word in line.words) for line in column)
        for column in columns
        if column
    )


def page_words(page) -> list[dict]:
    return page.extract_words(x_tolerance=WORD_X_TOLERANCE, extra_attrs=WORD_ATTRIBUTES)


def read_words(pdf_path: Path, page_number: int) -> list[dict]:
    with pdfplumber.open(pdf_path) as pdf:
        return page_words(pdf.pages[page_number - 1])


def parse_page(pdf_path: Path, page_number: int) -> list[PriceRow]:
    return parse_words(read_words(pdf_path, page_number))


def parse_result(entry: ManifestEntry, page_number: int, layout_text: str) -> PageResult | None:
    rows = parse_page(Path(entry.paths[0]), page_number)
    if not rows:
        return None
    return PageResult(
        sha256=entry.sha256,
        vendor=entry.vendor,
        page_number=page_number,
        method=ExtractionMethod.TEXT_LAYER,
        rows=rows,
        numeric_tokens_in_source=count_numeric_tokens(layout_text),
    )
