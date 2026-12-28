import re
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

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
    if bare is None or edge - last.x1 > EDGE_TOLERANCE or previous is None:
        return None
    value = price_value(bare)
    return Price(value, "") if value is not None else None


def trailing_number_count(line: Line) -> int:
    count = 0
    for word in reversed(line.words):
        if not BARE_PRICE.match(word.text):
            break
        count += 1
    return count


def is_number_run(line: Line) -> bool:
    return trailing_number_count(line) >= 2


def clean_name(parts: list[str]) -> str:
    return " ".join(LEADER.sub(" ", " ".join(parts)).split())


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


def column_rows(column: list[Line], edge: float) -> list[PriceRow]:
    pitch = line_pitch(column)
    single_line = uses_single_line_items(column, edge)
    state = ColumnState()
    rows: list[PriceRow] = []
    for line in column:
        if starts_new_block(state, line, pitch):
            state.pending = []
        state.last_top = line.top
        if line.is_header:
            state.category = clean_name([word.text for word in line.words])
            state.pending = []
            continue
        if is_number_run(line):
            state.pending = []
            continue
        price = line_price(line, edge)
        if price is None:
            text = clean_name([word.text for word in line.words])
            if single_line:
                state.category = text or state.category
            else:
                state.pending.append(text)
            continue
        product = clean_name(state.pending + line_name(line, price))
        state.pending = []
        if product:
            rows.append(PriceRow(category=state.category, product=product, price_sgd=price.value))
    return rows


def line_pitch(lines: list[Line]) -> float:
    gaps = sorted(b.top - a.top for a, b in zip(lines, lines[1:]) if b.top > a.top)
    return gaps[len(gaps) // 2] if gaps else 1.0


def parse_words(raw_words: list[dict]) -> list[PriceRow]:
    lines = group_lines([to_word(raw) for raw in raw_words if raw["text"].strip()])
    edges = column_edges(lines)
    rows: list[PriceRow] = []
    for column, edge in zip(split_columns(lines, edges), edges):
        rows.extend(column_rows(column, edge))
    return rows


def read_words(pdf_path: Path, page_number: int) -> list[dict]:
    with pdfplumber.open(pdf_path) as pdf:
        page = pdf.pages[page_number - 1]
        return page.extract_words(x_tolerance=WORD_X_TOLERANCE, extra_attrs=WORD_ATTRIBUTES)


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
