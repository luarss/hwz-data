import re
import statistics
from dataclasses import dataclass, field, replace
from enum import StrEnum

from hwz_ocr.schema import MAX_PRICE_SGD, MIN_PRICE_SGD, PriceRow

CELL_PATTERN = re.compile(r"\S+(?: \S+)*")
WORD_PATTERN = re.compile(r"\S+")
SPACED_CURRENCY = re.compile(r"\$\s+")
NUMBER_WORD = re.compile(r"^\$?(\d{1,3}(?:,\d{3})+|\d{1,5})(\.\d{1,2})?$")
GLUED_NUMBER_WORD = re.compile(r"^\d{2,5}$")
SINGLE_DIGIT = re.compile(r"^\d$")
CAPACITY = re.compile(r"\d+(?:TB|GB|G|T)", re.IGNORECASE)
GLUED_CAPACITIES = re.compile(r"^(?:\d+(?:TB|GB|G|T)){2,}$", re.IGNORECASE)
MODEL_LABEL = re.compile(r"^(?=.*\d)[A-Za-z0-9+\-]+(?: [A-Za-z]{1,2})?$")
DATE_FRAGMENT = re.compile(
    r"^\d{1,2}\W*\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", re.IGNORECASE
)
TRAILING_LEADER = re.compile(r"[.…\s]+$")
CURLY_QUOTES = str.maketrans({"”": '"', "“": '"', "″": '"'})
PLACEHOLDER_WORDS = frozenset({"na", "n/a", "ask", "sold", "call", "tba", "-", "``", "enq"})
BUNDLE_CATEGORY = "Motherboard + CPU Bundle"
BUNDLE_WORD = "bundle"
MIN_BOUNDARY_OPENERS = 3
BOUNDARY_MERGE_GAP = 3
BOUNDARY_JITTER = 1
BOUNDARY_LINE_SLACK = 3
ANCHOR_LINE_WINDOW = 6
ANCHOR_END_SLACK = 2
MIN_NAME_LETTERS = 3
MAX_HEADER_WORDS = 7
MAX_VARIANT_WORDS = 2
HEADER_UPPERCASE_SHARE = 0.8
HEADING_REACH_LINES = 2
MAX_HEADER_SCAN_LINES = 40
LABEL_RANGE_SLACK = 1
MAX_LABEL_LENGTH = 8
MAX_LABEL_WORDS = 2
MIN_LABELS = 2
MIN_ALIGN_TOLERANCE = 2
MAX_UNIT_LENGTH = 2
MAX_VALUE_GAP = 3
MIN_POSITION_GAP = 3
MIN_HEADER_WORD = 3
SPACED_LETTERS = re.compile(r"\b(?:[A-Za-z] ){2,}[A-Za-z]\b")
NEIGHBOUR_DRIFT = 3
MIN_PRODUCT_WORDS = 2
CELL_LEFT_REACH = 6
NEAREST_PITCH_SHARE = 0.75
NAME_LEFT_SLACK = 2
CENTRED_DRIFT = 6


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
    spaced: bool = False

    @property
    def is_cell_price(self) -> bool:
        return self.kind == Kind.PRICE and self.standalone

    @property
    def is_value(self) -> bool:
        return self.kind in (Kind.PRICE, Kind.PLACEHOLDER)

    @property
    def center(self) -> float:
        return (self.start + self.end) / 2

    @property
    def price(self) -> float | None:
        return parse_price(self.text) if self.kind == Kind.PRICE else None


@dataclass(frozen=True)
class Cell:
    start: int
    end: int
    text: str
    split_from_glued: bool = False

    @property
    def center(self) -> float:
        return (self.start + self.end) / 2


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
    value_panel: int | None = None

    @property
    def values(self) -> list[Piece]:
        if not self.pieces[-1].is_value:
            return []
        count = 1
        for piece in reversed(self.pieces[:-1]):
            if not (piece.is_cell_price or piece.kind == Kind.PLACEHOLDER):
                break
            count += 1
        return self.pieces[len(self.pieces) - count :]

    @property
    def name_pieces(self) -> list[Piece]:
        return self.pieces[: len(self.pieces) - len(self.values)]

    @property
    def ends_with_value(self) -> bool:
        last = self.pieces[-1]
        return last.is_cell_price or last.kind == Kind.PLACEHOLDER

    @property
    def start(self) -> int:
        return self.pieces[0].start


@dataclass(frozen=True)
class PriceAnchor:
    line: int
    panel: int
    end: int


@dataclass(frozen=True)
class Header:
    line: int
    model_cells: list[Cell]
    tier_cells: list[Cell]
    title: str

    @property
    def is_bundle(self) -> bool:
        return bool(self.tier_cells) or BUNDLE_WORD in self.title.lower()

    def labels_for(self, values: list[Piece], trust_position: bool) -> list[str] | None:
        models = aligned_cells(self.model_cells, values, trust_position)
        if models is None:
            return None
        tolerance = max(
            MIN_ALIGN_TOLERANCE, min(pitches(self.model_cells), default=0) * NEAREST_PITCH_SHARE
        )
        labels = []
        for model in models:
            tier = self.tier_for(model, tolerance)
            labels.append(f"{tier.text} {model.text}" if tier else model.text)
        return labels

    def tier_for(self, model: Cell, tolerance: float) -> Cell | None:
        ordered_tiers = sorted(self.tier_cells, key=lambda cell: cell.start)
        ordered_models = sorted(self.model_cells, key=lambda cell: cell.start)
        if len(ordered_tiers) == len(ordered_models):
            return ordered_tiers[ordered_models.index(model)]
        suffixes = [cell for cell in ordered_models if cell.text[0].isalpha()]
        if suffixes and len(suffixes) == len(ordered_tiers):
            return ordered_tiers[suffixes.index(model)] if model in suffixes else None
        return nearest_cell(self.tier_cells, model.center, tolerance)


def pitches(cells: list[Cell]) -> list[float]:
    centers = sorted(cell.center for cell in cells)
    return [after - before for before, after in zip(centers, centers[1:])]


def aligned_in_order(cells: list[Cell], values: list[Piece]) -> list[Cell] | None:
    ordered = sorted(cells, key=lambda cell: cell.start)
    limit = max([MIN_ALIGN_TOLERANCE, *pitches(cells)])
    if abs(ordered[0].center - values[0].center) > limit:
        return None
    return ordered


def aligned_by_position(cells: list[Cell], values: list[Piece]) -> list[Cell] | None:
    tolerance = max(MIN_ALIGN_TOLERANCE, min(pitches(cells), default=0) * NEAREST_PITCH_SHARE)
    matched = [nearest_cell(cells, value.center, tolerance) for value in values]
    if any(cell is None for cell in matched) or len(set(map(id, matched))) != len(matched):
        return None
    return matched


def aligned_cells(
    cells: list[Cell], values: list[Piece], trust_position: bool
) -> list[Cell] | None:
    if not cells:
        return None
    if len(cells) == len(values):
        return aligned_in_order(cells, values)
    if not trust_position or any(cell.split_from_glued for cell in cells):
        return None
    if any(value.spaced for value in values):
        return None
    return aligned_by_position(cells, values)


@dataclass
class Page:
    raw_lines: list[str]
    lines: list[list[Piece]]
    headers: dict[tuple[int, int], "Header"] = field(default_factory=dict)
    label_lines: dict[tuple[int, int], int] = field(default_factory=dict)
    label_starts: set[tuple[int, int]] = field(default_factory=set)


def nearest_cell(cells: list[Cell], center: float, tolerance: float) -> Cell | None:
    if not cells:
        return None
    best = min(cells, key=lambda cell: abs(cell.center - center))
    return best if abs(best.center - center) <= tolerance else None


def is_price_word(word: str) -> bool:
    return parse_price(word) is not None


def is_placeholder(text: str) -> bool:
    return text.lower() in PLACEHOLDER_WORDS


def split_digit_piece(line_index: int, match: re.Match, words: list[re.Match]) -> Piece | None:
    if len(words) < 2 or not all(SINGLE_DIGIT.match(word.group()) for word in words):
        return None
    digits = "".join(word.group() for word in words)
    end = match.start() + len(digits)
    return Piece(line_index, match.start(), end, digits, Kind.PRICE, spaced=True)


def leading_price_pieces(line_index: int, match: re.Match, words: list[re.Match]) -> list[Piece]:
    pieces = []
    for index, word in enumerate(words):
        if not is_price_word(word.group()):
            break
        start = match.start() + word.start()
        following = words[index + 1].group() if index + 1 < len(words) else None
        standalone = following is None or is_price_word(following)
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
    merged = split_digit_piece(line_index, match, words)
    if merged is not None:
        return [merged]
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


def line_cells(line: str) -> list[Cell]:
    return [
        Cell(match.start(), match.end(), match.group()) for match in CELL_PATTERN.finditer(line)
    ]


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


def joins_values(piece: Piece, current: Segment, panel: int) -> bool:
    if not current.ends_with_value:
        return piece.is_cell_price or current.pieces[-1].kind != Kind.PLACEHOLDER
    gap = piece.start - current.pieces[-1].end
    return panel == current.value_panel or gap <= MAX_VALUE_GAP


def opens_segment(piece: Piece, current: Segment | None, panel: int) -> bool:
    if current is None:
        return True
    if piece.glued:
        return False
    if piece.is_cell_price or piece.kind == Kind.PLACEHOLDER:
        return not joins_values(piece, current, panel)
    return current.ends_with_value or panel != current.panel


def with_panel_closers(pieces: list[Piece], panels: list[int]) -> list[Piece]:
    fixed = list(pieces)
    for index, (piece, following) in enumerate(zip(pieces, pieces[1:])):
        leading_price = piece.kind == Kind.PRICE and not piece.standalone and not piece.glued
        if leading_price and following.kind == Kind.TEXT and panels[index + 1] > panels[index]:
            fixed[index] = replace(piece, standalone=True)
    return fixed


def line_segments(pieces: list[Piece], boundaries: list[Boundary]) -> list[Segment]:
    panels = [panel_of(piece, boundaries) for piece in pieces]
    segments: list[Segment] = []
    for piece, panel in zip(with_panel_closers(pieces, panels), panels):
        current = segments[-1] if segments else None
        if opens_segment(piece, current, panel):
            current = Segment(piece.line, panel)
            segments.append(current)
        if piece.is_value and current.value_panel is None:
            current.value_panel = panel
        current.pieces.append(piece)
    return segments


def price_anchors(segments: list[Segment]) -> list[PriceAnchor]:
    anchors = []
    for segment in segments:
        values = segment.values
        if len(values) == 1 and values[0].kind == Kind.PRICE and not values[0].glued:
            anchors.append(PriceAnchor(segment.line, segment.panel, values[0].end))
    return anchors


def glued_price_accepted(segment: Segment, price: Piece, anchors: list[PriceAnchor]) -> bool:
    nearby = [
        anchor.end
        for anchor in anchors
        if anchor.panel == segment.panel and abs(anchor.line - segment.line) <= ANCHOR_LINE_WINDOW
    ]
    if not nearby:
        return False
    return price.end >= statistics.median(nearby) - ANCHOR_END_SLACK


def name_cells(pieces: list[Piece]) -> list[str]:
    cells: list[str] = []
    previous_end = None
    for piece in pieces:
        text = joined_spaced_letters(piece.text.translate(CURLY_QUOTES))
        if previous_end is not None and piece.start - previous_end <= 1:
            cells[-1] = f"{cells[-1]} {text}"
        else:
            cells.append(text)
        previous_end = piece.end
    if cells:
        cells[-1] = TRAILING_LEADER.sub("", cells[-1])
    return [cell for cell in cells if cell]


def segment_name(pieces: list[Piece]) -> str:
    return " ".join(name_cells(pieces))


def joined_spaced_letters(text: str) -> str:
    return SPACED_LETTERS.sub(lambda match: match.group().replace(" ", ""), text)


def is_variant_cell(cell: str) -> bool:
    return any(character.isdigit() for character in cell) and len(cell.split()) <= MAX_VARIANT_WORDS


def split_variant(cells: list[str]) -> tuple[str, str | None]:
    product_cells = list(cells)
    variant_cells: list[str] = []
    while len(product_cells) > 1 and is_variant_cell(product_cells[-1]):
        variant_cells.insert(0, product_cells.pop())
    if len(" ".join(product_cells).split()) < MIN_PRODUCT_WORDS:
        return " ".join(cells), None
    return " ".join(product_cells), " ".join(variant_cells) or None


def has_name(text: str) -> bool:
    return sum(character.isalpha() for character in text) >= MIN_NAME_LETTERS


def looks_like_header(text: str) -> bool:
    letters = [character for character in text if character.isalpha()]
    if not letters or len(text.split()) > MAX_HEADER_WORDS or "," in text:
        return False
    if not any(word.isalpha() and len(word) >= MIN_HEADER_WORD for word in text.split()):
        return False
    uppercase = sum(1 for character in letters if character.isupper())
    return uppercase / len(letters) >= HEADER_UPPERCASE_SHARE


def cells_in_range(line: str, low: float, high: float) -> list[Cell]:
    return [
        cell
        for cell in line_cells(line)
        if cell.end > low and cell.start < high and cell.start >= low - CELL_LEFT_REACH
    ]


def is_unit_word(word: str) -> bool:
    return word.isalpha() and len(word) <= MAX_UNIT_LENGTH


def split_capacities(word: Cell) -> list[Cell]:
    if not GLUED_CAPACITIES.match(word.text):
        return [word]
    return [
        Cell(word.start + match.start(), word.start + match.end(), match.group(), True)
        for match in CAPACITY.finditer(word.text)
    ]


def label_tokens(cells: list[Cell]) -> list[Cell]:
    tokens: list[Cell] = []
    for cell in cells:
        previous = None
        for match in WORD_PATTERN.finditer(cell.text):
            start, word = cell.start + match.start(), match.group()
            if previous is not None and previous.text.isdigit() and is_unit_word(word):
                tokens[-1] = Cell(previous.start, start + len(word), f"{previous.text} {word}")
            else:
                tokens.extend(split_capacities(Cell(start, start + len(word), word)))
            previous = tokens[-1]
    return tokens


def is_value_text(text: str) -> bool:
    return all(is_price_word(word) or is_placeholder(word) for word in text.split())


def is_label_cell(cell: Cell) -> bool:
    return len(cell.text) <= MAX_LABEL_LENGTH and len(cell.text.split()) <= MAX_LABEL_WORDS


def has_letter(cells: list[Cell]) -> bool:
    return any(character.isalpha() for cell in cells for character in cell.text)


def has_name_left(line: str, name_start: int, low: float) -> bool:
    return any(
        has_letter([cell])
        for cell in line_cells(line)
        if cell.end > name_start + NAME_LEFT_SLACK and cell.start < low
    )


def is_model_label(cell: Cell) -> bool:
    return is_label_cell(cell) and MODEL_LABEL.match(cell.text) is not None


def is_label_line(cells: list[Cell]) -> bool:
    return (
        len(cells) >= MIN_LABELS
        and all(is_model_label(cell) for cell in cells)
        and has_letter(cells)
    )


def tier_cells(page: Page, line_index: int, low: float, high: float, name_start: int) -> list[Cell]:
    if line_index < 0:
        return []
    line = page.raw_lines[line_index]
    cells = [
        token for token in label_tokens(cells_in_range(line, low, high)) if token.center <= high
    ]
    if len(cells) < MIN_LABELS or not all(is_label_cell(cell) for cell in cells):
        return []
    if not any(is_value_text(cell.text) for cell in cells):
        return cells
    return [] if has_name_left(line, name_start, low) else cells


def header_title(line: str, name_start: int, low: float) -> str:
    cells = [
        cell
        for cell in line_cells(line)
        if cell.start >= name_start - NAME_LEFT_SLACK and cell.end <= low
    ]
    while len(cells) > 1 and is_model_label(cells[-1]):
        cells.pop()
    return " ".join(cell.text for cell in cells)


def extended_labels(line: str, tokens: list[Cell], wanted: int) -> list[Cell]:
    extended = list(tokens)
    following = [
        token for token in label_tokens(line_cells(line)) if token.start > tokens[-1].start
    ]
    for token in following:
        if len(extended) >= wanted or not is_model_label(token):
            break
        extended.append(token)
    preceding = [token for token in label_tokens(line_cells(line)) if token.end <= tokens[0].start]
    for token in reversed(preceding):
        if len(extended) >= wanted or not is_model_label(token):
            break
        extended.insert(0, token)
    return extended


def overlapping_cells(line: str, low: float, high: float) -> list[Cell]:
    return [cell for cell in line_cells(line) if cell.end > low and cell.start < high]


def overlapping_words(line: str, low: float, high: float) -> list[Cell]:
    words = [
        Cell(cell.start + match.start(), cell.start + match.end(), match.group())
        for cell in line_cells(line)
        if cell.start >= low - CELL_LEFT_REACH
        for match in WORD_PATTERN.finditer(cell.text)
    ]
    return [word for word in words if word.end > low and word.start < high]


def is_neighbour_text(cell: Cell, values: list[Piece]) -> bool:
    if is_model_label(cell) or is_value_text(cell.text):
        return False
    return cell.start >= values[-1].start - NEIGHBOUR_DRIFT


def before_neighbour_text(tokens: list[Cell], values: list[Piece]) -> list[Cell]:
    for index, token in enumerate(tokens):
        if is_neighbour_text(token, values):
            return tokens[:index]
    return tokens


def label_line_tokens(line: str, values: list[Piece]) -> list[Cell] | None:
    low, high = values[0].start - LABEL_RANGE_SLACK, values[-1].end
    tokens = before_neighbour_text(label_tokens(overlapping_cells(line, low, high)), values)
    if not tokens or not all(is_model_label(token) for token in tokens):
        return None
    tokens = [token for token in tokens if token.end > low]
    return tokens if is_label_line(tokens) else None


def header_at(page: Page, above: int, values: list[Piece], name_start: int) -> Header | None:
    low, high = values[0].start - LABEL_RANGE_SLACK, values[-1].end
    line = page.raw_lines[above]
    tokens = label_line_tokens(line, values)
    if tokens is None:
        return None
    tokens = extended_labels(line, tokens, len(values))
    span_high = max(high, tokens[-1].end)
    tiers = tier_cells(page, above - 1, low, span_high, name_start)
    return Header(above, tokens, tiers, header_title(line, name_start, low))


def is_sibling_or_blank(line: str, values: list[Piece], name_start: int) -> bool:
    low, high = values[0].start - LABEL_RANGE_SLACK, values[-1].end
    words = [
        word
        for word in overlapping_words(line, low, high)
        if not is_stray_letter(word.text) and not is_neighbour_text(word, values)
    ]
    named = has_name_left(line, name_start, low)
    if not words:
        if not named or price_follows(line, low):
            return True
        return not looks_like_header(header_title(line, name_start, low))
    return named and all(is_value_text(word.text) for word in words)


def price_follows(line: str, low: float) -> bool:
    following = [cell for cell in line_cells(line) if cell.start >= low]
    return bool(following) and is_value_text(following[0].text)


def is_stray_letter(text: str) -> bool:
    return len(text) == 1 and text.isalpha()


def find_header(page: Page, line_index: int, values: list[Piece], name_start: int) -> Header | None:
    first_line = max(0, line_index - MAX_HEADER_SCAN_LINES)
    for above in range(line_index - 1, first_line - 1, -1):
        header = header_at(page, above, values, name_start)
        if header is not None:
            return header
        if not is_sibling_or_blank(page.raw_lines[above], values, name_start):
            return None
    return None


def labelled_row(product: str, price: Piece, label: str, header: Header) -> PriceRow:
    if header.is_bundle:
        return PriceRow(
            category=BUNDLE_CATEGORY, product=product, bundle_cpu=label, price_sgd=price.price
        )
    title = header.title.translate(CURLY_QUOTES) or None
    return PriceRow(category=title, product=product, variant=label, price_sgd=price.price)


def position_trusted(names: list[Piece], values: list[Piece]) -> bool:
    return not names or values[0].start - names[-1].end >= MIN_POSITION_GAP


def labelled_rows(
    names: list[Piece], product: str, values: list[Piece], header: Header
) -> list[PriceRow] | None:
    labels = header.labels_for(values, position_trusted(names, values))
    if labels is None:
        return None
    return [
        labelled_row(product, value, label, header)
        for value, label in zip(values, labels)
        if value.price is not None
    ]


def mark_label_line(page: Page, key: tuple[int, int], cells: list[Cell]) -> None:
    labels_end = max(cell.end for cell in cells)
    page.label_lines[key] = max(labels_end, page.label_lines.get(key, labels_end))


def text_after(pieces: list[Piece], position: int) -> list[Piece]:
    kept = []
    for piece in pieces:
        if piece.start > position or piece.kind != Kind.TEXT:
            kept.append(piece)
            continue
        words = [
            match
            for match in re.finditer(r"\S+", piece.text)
            if piece.start + match.start() > position
        ]
        if words:
            offset = words[0].start()
            kept.append(replace(piece, start=piece.start + offset, text=piece.text[offset:]))
    return kept


def label_line_row(segment: Segment, page: Page, anchors: list[PriceAnchor]) -> PriceRow | None:
    if len(segment.values) != 1 or segment.value_panel == segment.panel:
        return None
    labels_end = page.label_lines[(segment.line, segment.panel)]
    trimmed = replace(segment, pieces=text_after(segment.pieces, labels_end))
    if not trimmed.name_pieces:
        return None
    return single_row(trimmed, page, anchors)


def remember_header(page: Page, segment: Segment, header: Header) -> None:
    page.headers[(segment.line, segment.panel)] = header
    mark_label_line(page, (header.line, segment.panel), header.model_cells)
    page.label_starts.update((header.line, cell.start) for cell in header.model_cells)
    if header.tier_cells:
        mark_label_line(page, (header.line - 1, segment.panel), header.tier_cells)
        page.label_starts.update((header.line - 1, cell.start) for cell in header.tier_cells)


def matrix_candidates(segment: Segment) -> list[tuple[list[Piece], list[Piece]]]:
    names, values = segment.name_pieces, segment.values
    candidates = [(names, values)]
    if names and names[-1].glued:
        candidates.insert(0, (names[:-1], [names[-1], *values]))
    return candidates


def under_first_label(value: Piece, header: Header) -> bool:
    matched = aligned_by_position(header.model_cells, [value])
    first = min(header.model_cells, key=lambda cell: cell.start)
    return matched is not None and matched[0] is first


def glued_column_clear(values: list[Piece], header: Header) -> bool:
    return under_first_label(values[0], header) and not under_first_label(values[1], header)


def matrix_rows(segment: Segment, page: Page) -> list[PriceRow]:
    for names, values in matrix_candidates(segment):
        product = segment_name(names)
        header = find_header(page, segment.line, values, segment.start)
        if header is None or not has_name(product):
            continue
        if values[0].glued and not glued_column_clear(values, header):
            continue
        rows = labelled_rows(names, product, values, header)
        if rows is not None:
            remember_header(page, segment, header)
            return rows
    return []


def neighbour_header(page: Page, segment: Segment) -> Header | None:
    for line in (segment.line - 1, segment.line + 1):
        header = page.headers.get((line, segment.panel))
        if header is not None:
            return header
    above = [
        header
        for (line, panel), header in page.headers.items()
        if panel == segment.panel and header.line == segment.line - 1
    ]
    return above[0] if above else None


def without_label_prefix(page: Page, pieces: list[Piece]) -> list[Piece]:
    if not pieces or (pieces[0].line, pieces[0].start) not in page.label_starts:
        return pieces
    first = pieces[0]
    words = first.text.split(maxsplit=1)
    if len(words) < 2:
        return pieces[1:]
    rest_start = first.start + first.text.index(words[1])
    return [replace(first, start=rest_start, text=words[1]), *pieces[1:]]


def single_row(segment: Segment, page: Page, anchors: list[PriceAnchor]) -> PriceRow | None:
    price = segment.values[0]
    if price.kind != Kind.PRICE or price.price is None:
        return None
    if price.glued and not glued_price_accepted(segment, price, anchors):
        return None
    name_pieces = without_label_prefix(page, segment.name_pieces)
    cells = name_cells(name_pieces)
    header = neighbour_header(page, segment)
    if header is not None:
        rows = labelled_rows(name_pieces, " ".join(cells), [price], header)
        if rows and has_name(rows[0].product):
            return rows[0]
    product, variant = split_variant(cells)
    if not has_name(product) or is_date_fragment(product):
        return None
    return PriceRow(product=product, variant=variant, price_sgd=price.price)


def is_date_fragment(product: str) -> bool:
    return DATE_FRAGMENT.match(product) is not None


def is_heading(segment: Segment) -> bool:
    return all(piece.kind == Kind.TEXT for piece in segment.pieces) and looks_like_header(
        segment_name(segment.pieces)
    )


@dataclass
class Heading:
    text: str
    line: int
    confirmed: bool = False


def without_trailing_labels(text: str) -> str:
    words = text.split()
    while len(words) > 1 and is_model_label(Cell(0, len(words[-1]), words[-1])):
        words.pop()
    return " ".join(words)


def category_for(headings: dict[int, Heading], segment: Segment) -> str | None:
    heading = headings.get(segment.panel)
    if heading is None:
        return None
    if not heading.confirmed and segment.line - heading.line > HEADING_REACH_LINES:
        return None
    heading.confirmed = True
    return without_trailing_labels(heading.text.translate(CURLY_QUOTES))


def page_segments(page: Page) -> list[Segment]:
    boundaries = panel_boundaries(page.lines)
    segments = []
    for index, pieces in enumerate(page.lines):
        active = [boundary for boundary in boundaries if boundary.active_on(index)]
        segments.extend(line_segments(pieces, active))
    return segments


def cell_over(cells: list[Cell], target: Cell) -> Cell | None:
    return next(
        (cell for cell in cells if cell.start < target.end and target.start < cell.end), None
    )


def straddled_row(above: list[Cell], cells: list[Cell], below: list[Cell]) -> list[PriceRow]:
    rows = []
    for cell in cells:
        price = parse_price(cell.text)
        first = cell_over(above, cell)
        second = None if first is None else cell_over(below, first)
        if price is None or second is None:
            continue
        continued = abs(first.center - second.center) <= CENTRED_DRIFT and "," in first.text
        if not continued or parse_price(first.text.split()[-1]) or parse_price(second.text):
            continue
        rows.append(PriceRow(product=first.text.rstrip(", "), variant=second.text, price_sgd=price))
    return rows


def straddled_rows(raw_lines: list[str]) -> list[PriceRow]:
    cells = [line_cells(line) for line in raw_lines]
    return [
        row
        for above, middle, below in zip(cells, cells[1:], cells[2:])
        for row in straddled_row(above, middle, below)
    ]


def parse_rows(layout_text: str) -> list[PriceRow]:
    raw_lines = layout_text.splitlines()
    page = Page(raw_lines, [line_pieces(index, line) for index, line in enumerate(raw_lines)])
    segments = page_segments(page)
    anchors = price_anchors(segments)
    matrix_output = {
        id(segment): matrix_rows(segment, page) for segment in segments if len(segment.values) > 1
    }
    headings: dict[int, Heading] = {}
    rows: list[PriceRow] = []
    for segment in segments:
        if (segment.line, segment.panel) in page.label_lines:
            headings.pop(segment.panel, None)
            row = label_line_row(segment, page, anchors)
            if row is not None:
                rows.append(row)
            continue
        if is_heading(segment):
            headings[segment.panel] = Heading(segment_name(segment.pieces), segment.line)
        elif len(segment.values) > 1:
            rows.extend(matrix_output[id(segment)])
        elif segment.values:
            row = single_row(segment, page, anchors)
            if row is not None and row.category is None:
                row = row.model_copy(update={"category": category_for(headings, segment)})
            if row is not None:
                rows.append(row)
    return rows + straddled_rows(raw_lines)
