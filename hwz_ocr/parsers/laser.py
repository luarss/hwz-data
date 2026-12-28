import re
import statistics
from dataclasses import dataclass, field
from enum import StrEnum

from hwz_ocr.schema import MAX_PRICE_SGD, MIN_PRICE_SGD, PriceRow

CELL_PATTERN = re.compile(r"\S+(?: \S+)*")
WORD_PATTERN = re.compile(r"\S+")
SPACED_CURRENCY = re.compile(r"\$\s+")
NUMBER_WORD = re.compile(r"^\$?(\d{1,3}(?:,\d{3})+|\d{1,5})(\.\d{1,2})?$")
GLUED_NUMBER_WORD = re.compile(r"^\d{2,5}$")
CURLY_QUOTES = str.maketrans({"”": '"', "“": '"', "″": '"'})
PLACEHOLDER_WORDS = frozenset({"na", "n/a", "ask", "sold", "call", "tba", "-", "``", "enq"})
MIN_BOUNDARY_OPENERS = 3
BOUNDARY_MERGE_GAP = 3
BOUNDARY_JITTER = 1
BOUNDARY_LINE_SLACK = 3
ANCHOR_LINE_WINDOW = 6
ANCHOR_END_SLACK = 2
MIN_NAME_LETTERS = 3
MAX_HEADER_WORDS = 7
MAX_VARIANT_WORDS = 2
HEADER_UPPERCASE_SHARE = 0.6


def parse_price(text: str) -> float | None:
    match = NUMBER_WORD.match(text)
    if match is None:
        return None
    value = float(match.group(1).replace(",", "") + (match.group(2) or ""))
    return value if MIN_PRICE_SGD <= value <= MAX_PRICE_SGD else None


class Kind(StrEnum):
    TEXT = "text"
    PRICE = "price"
    PLACEHOLDER = "placeholder"


@dataclass(frozen=True)
class Piece:
    line: int
    start: int
    end: int
    text: str
    kind: Kind
    standalone: bool = True
    glued: bool = False

    @property
    def is_cell_price(self) -> bool:
        return self.kind == Kind.PRICE and self.standalone

    @property
    def price(self) -> float | None:
        return parse_price(self.text) if self.kind == Kind.PRICE else None


@dataclass
class Boundary:
    start: int
    first_line: int
    last_line: int

    def active_on(self, line: int) -> bool:
        return self.first_line - BOUNDARY_LINE_SLACK <= line <= self.last_line + BOUNDARY_LINE_SLACK


@dataclass
class Segment:
    line: int
    panel: int
    pieces: list[Piece] = field(default_factory=list)

    @property
    def closer(self) -> Piece | None:
        last = self.pieces[-1]
        return last if last.kind in (Kind.PRICE, Kind.PLACEHOLDER) else None

    @property
    def ends_with_cell_price(self) -> bool:
        return self.pieces[-1].is_cell_price

    @property
    def name_pieces(self) -> list[Piece]:
        return self.pieces[:-1] if self.closer else self.pieces

    @property
    def standalone_prices(self) -> list[Piece]:
        return [piece for piece in self.pieces if piece.is_cell_price]


@dataclass(frozen=True)
class PriceAnchor:
    line: int
    panel: int
    end: int


def is_price_word(word: str) -> bool:
    return parse_price(word) is not None


def is_placeholder(text: str) -> bool:
    return text.lower() in PLACEHOLDER_WORDS


def leading_price_pieces(line_index: int, match: re.Match, words: list[re.Match]) -> list[Piece]:
    pieces = []
    for index, word in enumerate(words):
        if not is_price_word(word.group()):
            break
        start = match.start() + word.start()
        standalone = index == len(words) - 1
        end = start + len(word.group())
        pieces.append(Piece(line_index, start, end, word.group(), Kind.PRICE, standalone))
    return pieces


def text_pieces(line_index: int, match: re.Match, words: list[re.Match]) -> list[Piece]:
    first, last = words[0], words[-1]
    text_start = match.start() + first.start()
    if len(words) > 1 and GLUED_NUMBER_WORD.match(last.group()):
        text = match.group()[first.start() : last.start()].rstrip()
        glued_start = match.start() + last.start()
        return [
            Piece(line_index, text_start, text_start + len(text), text, Kind.TEXT),
            Piece(line_index, glued_start, match.end(), last.group(), Kind.PRICE, False, True),
        ]
    text = match.group()[first.start() :]
    kind = Kind.PLACEHOLDER if is_placeholder(text) else Kind.TEXT
    return [Piece(line_index, text_start, match.end(), text, kind)]


def cell_pieces(line_index: int, match: re.Match) -> list[Piece]:
    words = list(WORD_PATTERN.finditer(match.group()))
    pieces = leading_price_pieces(line_index, match, words)
    remaining = words[len(pieces) :]
    if remaining:
        pieces.extend(text_pieces(line_index, match, remaining))
    return pieces


def merge_currency(cells: list[re.Match], line: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for cell in cells:
        if spans and line[spans[-1][0] : spans[-1][1]] == "$":
            spans[-1] = (spans[-1][0], cell.end())
        else:
            spans.append((cell.start(), cell.end()))
    return spans


def line_pieces(line_index: int, line: str) -> list[Piece]:
    pieces: list[Piece] = []
    for start, end in merge_currency(list(CELL_PATTERN.finditer(line)), line):
        padded = " " * start + SPACED_CURRENCY.sub("$", line[start:end])
        for match in CELL_PATTERN.finditer(padded):
            pieces.extend(cell_pieces(line_index, match))
    return pieces


def panel_openers(lines: list[list[Piece]]) -> list[Piece]:
    openers = []
    for pieces in lines:
        for previous, piece in zip(pieces, pieces[1:]):
            closes = previous.is_cell_price or previous.kind == Kind.PLACEHOLDER
            if piece.kind == Kind.TEXT and closes:
                openers.append(piece)
    return openers


def seed_groups(openers: list[Piece]) -> list[list[Piece]]:
    by_start: dict[int, list[Piece]] = {}
    for piece in openers:
        by_start.setdefault(piece.start, []).append(piece)
    groups: list[list[Piece]] = []
    previous_start = None
    for start in sorted(by_start):
        if len(by_start[start]) < MIN_BOUNDARY_OPENERS:
            continue
        if previous_start is not None and start - previous_start <= BOUNDARY_MERGE_GAP:
            groups[-1].extend(by_start[start])
        else:
            groups.append(list(by_start[start]))
        previous_start = start
    return groups


def panel_boundaries(lines: list[list[Piece]]) -> list[Boundary]:
    boundaries = []
    for group in seed_groups(panel_openers(lines)):
        first = min(piece.line for piece in group)
        last = max(piece.line for piece in group)
        start = min(piece.start for piece in group) - BOUNDARY_JITTER
        boundaries.append(Boundary(start, first, last))
    return boundaries


def panel_of(piece: Piece, boundaries: list[Boundary]) -> int:
    return sum(1 for boundary in boundaries if boundary.start <= piece.start)


def opens_segment(piece: Piece, current: Segment | None, panel: int) -> bool:
    if current is None or current.pieces[-1].kind == Kind.PLACEHOLDER:
        return True
    if piece.is_cell_price or piece.glued:
        return False
    if piece.kind == Kind.PLACEHOLDER:
        return current.ends_with_cell_price
    return current.ends_with_cell_price or panel != current.panel


def line_segments(pieces: list[Piece], boundaries: list[Boundary]) -> list[Segment]:
    segments: list[Segment] = []
    for piece in pieces:
        panel = panel_of(piece, boundaries)
        current = segments[-1] if segments else None
        if opens_segment(piece, current, panel):
            current = Segment(piece.line, panel)
            segments.append(current)
        current.pieces.append(piece)
    return segments


def price_anchors(segments: list[Segment]) -> list[PriceAnchor]:
    return [
        PriceAnchor(segment.line, segment.panel, segment.closer.end)
        for segment in segments
        if segment.closer is not None
        and segment.closer.kind == Kind.PRICE
        and not segment.closer.glued
    ]


def glued_price_accepted(segment: Segment, anchors: list[PriceAnchor]) -> bool:
    nearby = [
        anchor.end
        for anchor in anchors
        if anchor.panel == segment.panel and abs(anchor.line - segment.line) <= ANCHOR_LINE_WINDOW
    ]
    if not nearby:
        return False
    return segment.closer.end >= statistics.median(nearby) - ANCHOR_END_SLACK


def name_cells(pieces: list[Piece]) -> list[str]:
    cells: list[str] = []
    previous_end = None
    for piece in pieces:
        text = piece.text.translate(CURLY_QUOTES)
        if previous_end is not None and piece.start - previous_end <= 1:
            cells[-1] = f"{cells[-1]} {text}"
        else:
            cells.append(text)
        previous_end = piece.end
    return cells


def segment_name(pieces: list[Piece]) -> str:
    return " ".join(name_cells(pieces))


def is_variant_cell(cell: str) -> bool:
    return any(character.isdigit() for character in cell) and len(cell.split()) <= MAX_VARIANT_WORDS


def split_variant(cells: list[str]) -> tuple[str, str | None]:
    product_cells = list(cells)
    variant_cells: list[str] = []
    while len(product_cells) > 1 and is_variant_cell(product_cells[-1]):
        variant_cells.insert(0, product_cells.pop())
    return " ".join(product_cells), " ".join(variant_cells) or None


def has_name(text: str) -> bool:
    return sum(character.isalpha() for character in text) >= MIN_NAME_LETTERS


def looks_like_header(text: str) -> bool:
    letters = [character for character in text if character.isalpha()]
    if not letters or len(text.split()) > MAX_HEADER_WORDS:
        return False
    uppercase = sum(1 for character in letters if character.isupper())
    return uppercase / len(letters) >= HEADER_UPPERCASE_SHARE


def segment_row(
    segment: Segment, category: str | None, anchors: list[PriceAnchor]
) -> PriceRow | None:
    closer = segment.closer
    if closer is None or closer.price is None or len(segment.standalone_prices) > 1:
        return None
    if closer.glued and not glued_price_accepted(segment, anchors):
        return None
    product, variant = split_variant(name_cells(segment.name_pieces))
    if not has_name(product):
        return None
    return PriceRow(category=category, product=product, variant=variant, price_sgd=closer.price)


def is_heading(segment: Segment) -> bool:
    return all(piece.kind == Kind.TEXT for piece in segment.pieces) and looks_like_header(
        segment_name(segment.pieces)
    )


def parse_rows(layout_text: str) -> list[PriceRow]:
    lines = [line_pieces(index, line) for index, line in enumerate(layout_text.splitlines())]
    boundaries = panel_boundaries(lines)
    segments = []
    for index, pieces in enumerate(lines):
        active = [boundary for boundary in boundaries if boundary.active_on(index)]
        segments.extend(line_segments(pieces, active))
    anchors = price_anchors(segments)
    headers: dict[int, str] = {}
    rows: list[PriceRow] = []
    for segment in segments:
        if is_heading(segment):
            headers[segment.panel] = segment_name(segment.pieces)
            continue
        row = segment_row(segment, headers.get(segment.panel), anchors)
        if row is not None:
            rows.append(row)
    return rows
