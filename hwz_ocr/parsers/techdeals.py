import re
import statistics
from dataclasses import dataclass, field, replace
from pathlib import Path

import pdfplumber

from hwz_ocr.grid import BOARD_CATEGORY, BUNDLE_CATEGORY
from hwz_ocr.schema import MAX_PRICE_SGD, MIN_PRICE_SGD, PriceRow

CHAR_GAP = 0.8
CHAR_OVERLAP = 0.3
SIZE_CHANGE = 0.05
BASELINE_SHIFT = 0.3
LINE_TOLERANCE = 2.0
COLUMN_TOLERANCE = 6.0
MAX_BRAND_WORDS = 3

AMOUNT_TEXT = re.compile(r"^\$?\s?([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*|0)(\.\d{1,2})?\*?$")
PLACEHOLDERS = frozenset({"-", "–", "—", "ask", "###", "n/a", "na", "tba"})
TAGS = frozenset({"promo"})
CAPACITY_LABEL = re.compile(r"^\d+(?:\.\d+)?\s?(?:GB|TB|G|T|MB)$", re.IGNORECASE)
PRICE_LABEL = "price"
CPU_MARKER = "CPU>"
CPU_MODEL = re.compile(r"^(?=(?:\D*\d){3})[0-9A-Z+]+$")
CPU_TIER = re.compile(r"^(?:i[3579]|R[3579]|U[3579])$")
GLUED_MODEL_BOUNDARY = re.compile(r"(?<=[A-Z+])(?=\d{4})")
SPEC_ROW_MARKER = re.compile(r">")
SPEC_VALUE_NAME = re.compile(r"^\d+(?:\.\d+)?\s?[A-Za-z]{0,3}$")
DATE_LIKE = re.compile(r"\b(?:20\d\d|\d{1,2}[-/]\d{1,2}|[A-Z][a-z]{2}-\d{2})\b")
MIN_TIER_CELLS = 3

DOLLAR = "$"
MAX_DOLLAR_GAP = 25.0
MAX_LABEL_GAP = 40.0
TITLE_SLACK = 10.0
TITLE_GAP_PITCHES = 2.3
SPLIT_LABEL_PITCHES = 0.75
DEFAULT_ROW_PITCH = 12.0
MAX_TITLE_LINES = 2
MIN_CARD_ANCHORS = 5
CARD_ANCHOR_SHARE = 0.5
SYSTEM_CARD_WIDTH = 170.0
OFFER_PREFIX_GAP = 10.0
ADJACENT_LABEL_GAP = 15.0
NOTE_SLACK = 2.0
OFFER_NOTE_GAP = 25.0
LABEL_OVERLAP_SLACK = 6.0
SYSTEM_TITLE_REACH = 30.0
SAME_SIZE_SLACK = 0.5
RATING_REACH = 30.0
RATING = re.compile(r"^\d+(?:\.\d+)? ?(?:VA|TB|GB)$", re.IGNORECASE)
SYSTEM_TITLE_SIZE_RATIO = 1.25
CARD_SYSTEM_REACH = 100.0
MAX_SPLIT_LABEL_WORDS = 3
USUAL_PRICE_MARKER = re.compile(r"^U(?:\.P\.|\.?P\.?:)")
TABLE_NEIGHBOUR_GAP = 80.0
INLINE_OFFER = re.compile(r"([^/@*:(]+?)\s*@\s*\$\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?")
OFFER_NOTE = re.compile(r"^\(?\s*" + INLINE_OFFER.pattern + r"\s*\)?$")
MAX_OFFER_NOTE_WORDS = 4


@dataclass(frozen=True)
class Cell:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    char_starts: tuple[float, ...] = ()
    size: float = 0.0

    @property
    def center(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass
class Line:
    index: int
    middle: float
    cells: list[Cell]


def parse_page(pdf_path: Path, page_number: int) -> list[PriceRow]:
    return parse_cells(read_cells(pdf_path, page_number))


def read_cells(pdf_path: Path, page_number: int) -> list[Cell]:
    with pdfplumber.open(pdf_path) as pdf:
        chars = pdf.pages[page_number - 1].chars
    return unique_cells(cells_from_chars(chars))


def is_promotion_flyer(cells: list[Cell]) -> bool:
    return any(USUAL_PRICE_MARKER.match(cell.text) for cell in cells)


def parse_cells(cells: list[Cell]) -> list[PriceRow]:
    if is_promotion_flyer(cells):
        return []
    lines = group_lines(cells)
    if is_card_layout(lines):
        return parse_card_lines(lines)
    return parse_table_page(lines)


def starts_new_cell(previous: dict, char: dict) -> bool:
    return (
        abs(char["top"] - previous["top"]) > BASELINE_SHIFT
        or char["x0"] - previous["x1"] > CHAR_GAP
        or previous["x1"] - char["x0"] > CHAR_OVERLAP
        or abs(char["size"] - previous["size"]) > SIZE_CHANGE
    )


def cells_from_chars(chars: list[dict]) -> list[Cell]:
    runs: list[list[dict]] = []
    for char in chars:
        if runs and not starts_new_cell(runs[-1][-1], char):
            runs[-1].append(char)
        else:
            runs.append([char])
    cells = [cell_from_run(run) for run in runs]
    return [cell for cell in cells if cell is not None]


def cell_from_run(run: list[dict]) -> Cell | None:
    visible = [index for index, char in enumerate(run) if not char["text"].isspace()]
    if not visible:
        return None
    chars = run[visible[0] : visible[-1] + 1]
    return Cell(
        text="".join(char["text"] for char in chars),
        x0=chars[0]["x0"],
        x1=chars[-1]["x1"],
        top=min(char["top"] for char in chars),
        bottom=max(char["bottom"] for char in chars),
        char_starts=tuple(char["x0"] for char in chars),
        size=max(char["size"] for char in chars),
    )


def unique_cells(cells: list[Cell]) -> list[Cell]:
    seen: set[tuple[str, int, int]] = set()
    unique = []
    for cell in cells:
        key = (cell.text, round(cell.x0), round(cell.top))
        if key not in seen:
            seen.add(key)
            unique.append(cell)
    return unique


def group_lines(cells: list[Cell]) -> list[Line]:
    clusters: list[list[Cell]] = []
    for cell in sorted(cells, key=lambda cell: cell.middle):
        if clusters and cell.middle - clusters[-1][0].middle <= LINE_TOLERANCE:
            clusters[-1].append(cell)
        else:
            clusters.append([cell])
    return [
        Line(index, statistics.mean(cell.middle for cell in cluster), sorted(cluster, key=x_start))
        for index, cluster in enumerate(clusters)
    ]


def x_start(cell: Cell) -> float:
    return cell.x0


def parse_amount(text: str) -> float | None:
    match = AMOUNT_TEXT.match(text.strip())
    if not match:
        return None
    return float(match.group(1).replace(",", "") + (match.group(2) or ""))


def valid_price(amount: float | None) -> float | None:
    if amount is None or not MIN_PRICE_SGD <= amount <= MAX_PRICE_SGD:
        return None
    return amount


def is_placeholder(text: str) -> bool:
    return text.strip().lower() in PLACEHOLDERS


def is_value(cell: Cell) -> bool:
    return parse_amount(cell.text) is not None or is_placeholder(cell.text)


def is_tag(cell: Cell) -> bool:
    return cell.text.strip().lower() in TAGS


def is_column_label(cell: Cell) -> bool:
    text = cell.text.strip()
    return (
        CAPACITY_LABEL.match(text) is not None
        or text.lower() == PRICE_LABEL
        or text == CPU_MARKER
    )


def is_cpu_tier(cell: Cell) -> bool:
    return CPU_TIER.match(cell.text.strip()) is not None


@dataclass
class Segment:
    name: Cell
    line: Line
    values: list[Cell] = field(default_factory=list)
    labels: list[Cell] = field(default_factory=list)
    notes: list[Cell] = field(default_factory=list)
    offer_notes: list[Cell] = field(default_factory=list)

    @property
    def right_edge(self) -> float:
        return max(cell.x1 for cell in [self.name, *self.labels, *self.values])

    def note_for(self, value: Cell) -> Cell | None:
        notes = [*self.notes, *(self.labels if not self.is_header else [])]
        for note in notes:
            following = [other for other in self.values if other.x0 >= note.x1 - NOTE_SLACK]
            if following and min(following, key=lambda other: other.x0) is value:
                return note
        return None

    @property
    def is_cpu_header(self) -> bool:
        return any(label.text == CPU_MARKER for label in self.labels)

    @property
    def is_header(self) -> bool:
        return bool(self.labels) and (self.is_cpu_header or not self.values)

    @property
    def is_lone(self) -> bool:
        return not self.labels and not self.values


def accepts_label(segment: Segment | None, cell: Cell) -> bool:
    if segment is None:
        return False
    if segment.is_cpu_header:
        return CPU_MODEL.match(cell.text) is not None
    return not segment.values and is_column_label(cell)


def is_offer_note(cell: Cell) -> bool:
    match = OFFER_NOTE.match(cell.text.strip())
    return match is not None and len(match.group(1).split()) <= MAX_OFFER_NOTE_WORDS


def takes_offer_note(segment: Segment | None, cell: Cell) -> bool:
    if segment is None or segment.is_header or not is_offer_note(cell):
        return False
    return 0 <= cell.x0 - segment.right_edge <= OFFER_NOTE_GAP


def split_segments(line: Line, skipped: set[int]) -> list[Segment]:
    segments: list[Segment] = []
    current: Segment | None = None
    for cell in line.cells:
        if is_tag(cell) or id(cell) in skipped:
            continue
        if takes_offer_note(current, cell):
            current.offer_notes.append(cell)
        elif accepts_label(current, cell):
            current.labels.append(cell)
        elif is_value(cell) or (current is not None and current.values and is_column_label(cell)):
            if current is not None:
                current.values.append(cell)
        else:
            current = Segment(name=cell, line=line)
            segments.append(current)
    return segments


@dataclass(frozen=True)
class Column:
    center: float
    text: str
    bundle_cpu: str | None = None
    board_alone: bool = False


@dataclass
class Header:
    line: Line
    name: Cell
    columns: list[Column]
    category: str | None
    brand: str | None
    is_cpu_grid: bool

    def column_for(self, value: Cell) -> Column | None:
        nearest = min(self.columns, key=lambda column: abs(column.center - value.center))
        if abs(nearest.center - value.center) <= COLUMN_TOLERANCE:
            return nearest
        return None


def split_glued_label(cell: Cell) -> list[Cell]:
    boundaries = [match.start() for match in GLUED_MODEL_BOUNDARY.finditer(cell.text)]
    if not boundaries or len(cell.char_starts) != len(cell.text):
        return [cell]
    starts = [0, *boundaries]
    ends = [*boundaries, len(cell.text)]
    pieces = []
    for start, end in zip(starts, ends, strict=True):
        x0 = cell.char_starts[start]
        x1 = cell.char_starts[end] if end < len(cell.text) else cell.x1
        pieces.append(Cell(cell.text[start:end], x0, x1, cell.top, cell.bottom))
    return pieces


def nearest_tier(tiers: list[tuple[Line, Cell]], header_line: Line, center: float) -> str | None:
    above = [
        (line, cell)
        for line, cell in tiers
        if line.index < header_line.index and abs(cell.center - center) <= COLUMN_TOLERANCE
    ]
    if not above:
        return None
    return max(above, key=lambda pair: pair[0].index)[1].text


def cpu_columns(segment: Segment, tiers: list[tuple[Line, Cell]]) -> list[Column]:
    columns = []
    for label in segment.labels:
        if label.text == CPU_MARKER:
            columns.append(Column(label.center, label.text, board_alone=True))
            continue
        for piece in split_glued_label(label):
            tier = nearest_tier(tiers, segment.line, piece.center)
            bundle_cpu = f"{tier} {piece.text}" if tier else piece.text
            columns.append(Column(piece.center, piece.text, bundle_cpu=bundle_cpu))
    return columns


def header_category(name: Cell, previous: list["Header"]) -> str | None:
    if not DATE_LIKE.search(name.text):
        return name.text
    aligned = [header for header in previous if abs(header.name.x0 - name.x0) <= COLUMN_TOLERANCE]
    return aligned[-1].category if aligned else None


def build_header(segment: Segment, tiers: list[tuple[Line, Cell]], headers: list[Header]) -> Header:
    if segment.is_cpu_header:
        return Header(
            line=segment.line,
            name=segment.name,
            columns=cpu_columns(segment, tiers),
            category=BUNDLE_CATEGORY,
            brand=segment.name.text if is_brand_like(segment.name) else None,
            is_cpu_grid=True,
        )
    columns = [Column(label.center, label.text) for label in segment.labels]
    return Header(
        line=segment.line,
        name=segment.name,
        columns=columns,
        category=header_category(segment.name, headers),
        brand=None,
        is_cpu_grid=False,
    )


def is_brand_like(cell: Cell) -> bool:
    words = cell.text.split()
    letters = [character for character in cell.text if character.isalpha()]
    return (
        0 < len(words) <= MAX_BRAND_WORDS
        and bool(letters)
        and not any(character.isdigit() for character in cell.text)
        and "+" not in cell.text
    )


def priced_values(segment: Segment) -> list[Cell]:
    return [value for value in segment.values if valid_price(parse_amount(value.text)) is not None]


def starts_same_column(header: Header, segment: Segment) -> bool:
    return abs(header.name.x0 - segment.name.x0) <= COLUMN_TOLERANCE


def aligned_header(segment: Segment, headers: list[Header]) -> Header | None:
    priced = priced_values(segment)
    for header in reversed(headers):
        if header.line.index >= segment.line.index:
            continue
        if header.name.x0 > segment.name.x0 + COLUMN_TOLERANCE:
            continue
        if all(header.column_for(value) is not None for value in priced):
            return header
        if starts_same_column(header, segment):
            return header
    return None


@dataclass
class TableState:
    headers: list[Header] = field(default_factory=list)
    tiers: list[tuple[Line, Cell]] = field(default_factory=list)
    inline_labels: list[tuple[Line, Cell]] = field(default_factory=list)

    def inline_label_above(self, segment: Segment, value: Cell) -> Cell | None:
        for line, label in reversed(self.inline_labels):
            if line.index == segment.line.index - 1 and abs(label.center - value.center) <= COLUMN_TOLERANCE:
                return label
        return None


def row_for_value(
    segment: Segment, value: Cell, header: Header | None, state: TableState
) -> PriceRow | None:
    price = valid_price(parse_amount(value.text))
    if price is None:
        return None
    column = header.column_for(value) if header else None
    category = header.category if header else None
    brand = header.brand if header else None
    variant = None
    bundle_cpu = None
    if header is not None and column is None:
        inline_label = state.inline_label_above(segment, value)
        if inline_label is None or header.is_cpu_grid:
            return None
        variant = inline_label.text
    elif column is not None and header.is_cpu_grid:
        category = BOARD_CATEGORY if column.board_alone else BUNDLE_CATEGORY
        bundle_cpu = column.bundle_cpu
    elif segment.note_for(value) is not None:
        variant = segment.note_for(value).text
    elif column is not None and column.text.lower() != PRICE_LABEL:
        variant = column.text
    return PriceRow(
        category=category,
        brand=brand,
        product=segment.name.text,
        variant=variant,
        bundle_cpu=bundle_cpu,
        price_sgd=price,
    )


def rows_for_item(segment: Segment, state: TableState) -> list[PriceRow]:
    if SPEC_ROW_MARKER.search(segment.name.text) or SPEC_VALUE_NAME.match(segment.name.text):
        return []
    header = aligned_header(segment, state.headers)
    offers = offer_note_rows(segment, header)
    if header is None and len(segment.values) != 1:
        return offers
    rows = [row_for_value(segment, value, header, state) for value in segment.values]
    return [row for row in rows if row is not None] + offers


def offer_note_rows(segment: Segment, header: Header | None) -> list[PriceRow]:
    category = header.category if header and not header.is_cpu_grid else None
    rows = []
    for note in segment.offer_notes:
        for match in INLINE_OFFER.finditer(note.text):
            price = valid_price(parse_amount(match.group(2) + (match.group(3) or "")))
            if price is not None:
                variant = match.group(1).strip() or None
                rows.append(PriceRow(category=category, product=segment.name.text, variant=variant, price_sgd=price))
    return rows


def remember_inline_labels(segment: Segment, state: TableState) -> None:
    labels = [value for value in segment.values if is_column_label(value)]
    state.inline_labels.extend((segment.line, label) for label in labels)


def remember_tiers(line: Line, state: TableState) -> None:
    tiers = [cell for cell in line.cells if is_cpu_tier(cell)]
    if len(tiers) >= MIN_TIER_CELLS:
        state.tiers.extend((line, cell) for cell in tiers)


def parse_table_lines(lines: list[Line], skipped: set[int]) -> tuple[list[PriceRow], list[Cell]]:
    state = TableState()
    rows: list[PriceRow] = []
    lone_cells: list[Cell] = []
    for line in lines:
        remember_tiers(line, state)
        previous: Segment | None = None
        for segment in split_segments(line, skipped):
            if segment.is_header:
                state.headers.append(build_header(segment, state.tiers, state.headers))
            elif segment.values:
                item = joined_with_lone_name(previous, segment, state) or segment
                rows.extend(rows_for_item(item, state))
                remember_inline_labels(segment, state)
            else:
                lone_cells.append(segment.name)
                lone_cells.extend(segment.offer_notes)
            previous = segment
    return rows, lone_cells


def joined_with_lone_name(previous: Segment | None, segment: Segment, state: TableState) -> Segment | None:
    if previous is None or not previous.is_lone:
        return None
    joined = Segment(name=previous.name, line=segment.line, values=segment.values)
    header = aligned_header(joined, state.headers)
    if header is None or header is not aligned_header(segment, state.headers):
        return None
    if header.is_cpu_grid or not all(header.column_for(value) for value in priced_values(segment)):
        return None
    centers = [column.center for column in header.columns]
    if segment.name.x0 > max(centers):
        return None
    if segment.name.x1 <= min(centers) - COLUMN_TOLERANCE:
        name = Cell(
            text=f"{previous.name.text} {segment.name.text}",
            x0=previous.name.x0,
            x1=segment.name.x1,
            top=previous.name.top,
            bottom=previous.name.bottom,
            size=previous.name.size,
        )
        return Segment(name=name, line=segment.line, values=segment.values)
    joined.notes.append(segment.name)
    return joined


def is_offer_remark(cell: Cell) -> bool:
    return INLINE_OFFER.search(cell.text) is not None


def adjacent_label(line: Line, anchor: "Anchor", used: set[int]) -> Cell | None:
    adjacent = [
        cell
        for index, cell in enumerate(line.cells)
        if index not in used
        and cell.x0 < anchor.start
        and anchor.start - ADJACENT_LABEL_GAP <= cell.x1 <= anchor.start + LABEL_OVERLAP_SLACK
    ]
    if not adjacent:
        return None
    nearest = max(adjacent, key=lambda cell: cell.x1)
    if is_value(nearest) or is_tag(nearest) or is_offer_remark(nearest):
        return None
    return nearest


def stream_label(line: Line, first_index: int, anchor: "Anchor") -> Cell | None:
    index = first_index - 1
    reference_x = anchor.start
    while index >= 0 and is_offer_remark(line.cells[index]):
        reference_x = line.cells[index].x0
        index -= 1
    if index < 0:
        return None
    neighbour = line.cells[index]
    if is_value(neighbour) or is_tag(neighbour):
        return None
    if reference_x - neighbour.x1 > TABLE_NEIGHBOUR_GAP:
        return None
    return neighbour


def neighbour_label(line: Line, used: set[int], anchor: "Anchor") -> Cell | None:
    return adjacent_label(line, anchor, used) or stream_label(line, min(used), anchor)


def table_anchors(lines: list[Line]) -> tuple[list["Anchor"], set[int]]:
    anchors: list[Anchor] = []
    consumed: set[int] = set()
    for line in lines:
        for anchor, used in anchors_with_cells(line):
            label = neighbour_label(line, set(used), anchor)
            if label is not None:
                anchor.labels.append(label)
                consumed.add(id(label))
            consumed |= {id(line.cells[index]) for index in used}
            anchors.append(anchor)
    return anchors, consumed


def body_text_size(lines: list[Line]) -> float:
    sizes = [cell.size for line in lines for cell in line.cells]
    return statistics.median(sizes) if sizes else 0.0


def overlaps_card(cell: Cell, anchor: "Anchor") -> bool:
    return cell.x1 >= anchor.end - SYSTEM_CARD_WIDTH and cell.x0 <= anchor.end + TITLE_SLACK


def starts_card_of(cell: Cell, anchor: "Anchor") -> bool:
    return cell.x0 <= anchor.start + TITLE_SLACK and anchor.start - cell.x0 <= SYSTEM_CARD_WIDTH


def leads_offer_remark(line: Line, cell: Cell) -> bool:
    return any(
        is_offer_remark(other) and 0 <= other.x0 - cell.x1 <= OFFER_PREFIX_GAP
        for other in line.cells
        if other is not cell
    )


def system_title(
    lines: list[Line], anchor: "Anchor", body_size: float, reach: float = SYSTEM_TITLE_REACH
) -> Cell | None:
    for line in reversed(lines[: anchor.line.index]):
        if anchor.line.middle - line.middle > reach:
            return None
        titles = [
            cell
            for cell in line.cells
            if overlaps_card(cell, anchor)
            and starts_card_of(cell, anchor)
            and cell.size >= SYSTEM_TITLE_SIZE_RATIO * body_size
            and not is_value(cell)
            and not is_offer_remark(cell)
            and not leads_offer_remark(line, cell)
        ]
        if titles:
            return min(titles, key=lambda cell: abs(cell.x1 - anchor.end))
    return None


def dollar_row(lines: list[Line], anchor: "Anchor", body_size: float) -> PriceRow | None:
    if anchor.price is None:
        return None
    if anchor.labels:
        return PriceRow(product=anchor.labels[0].text, price_sgd=anchor.price)
    title = system_title(lines, anchor, body_size)
    if title is None:
        return None
    return PriceRow(product=stacked_title(lines, anchor, title, body_size), price_sgd=anchor.price)


def overlaps_horizontally(first: Cell, second: Cell) -> bool:
    return first.x0 < second.x1 and first.x1 > second.x0


def sits_by_title(cell: Cell, title: Cell) -> bool:
    return cell.x0 < title.x1 and cell.x1 > title.x0 - RATING_REACH


def continues_title(lines_before: list[Line], above: Cell, title: Cell) -> bool:
    if abs(above.size - title.size) > SAME_SIZE_SLACK:
        return False
    return not any(
        is_value(cell) and overlaps_horizontally(cell, title)
        for line in lines_before
        if line.middle > above.middle
        for cell in line.cells
    )


def stacked_title(lines: list[Line], anchor: "Anchor", title: Cell, body_size: float) -> str:
    title_line = next(line for line in lines if title in line.cells)
    above = system_title(lines[: title_line.index + 1], replace(anchor, line=title_line), body_size)
    if above is not None and not continues_title(lines[: title_line.index], above, title):
        above = None
    ratings = [
        cell
        for line in lines[title_line.index + 1 : anchor.line.index]
        for cell in line.cells
        if RATING.match(cell.text) and sits_by_title(cell, title)
    ]
    return " ".join(cell.text for cell in [above, title, *ratings] if cell is not None)


def banner_cells(lines: list[Line], body_size: float, consumed: set[int]) -> list[Cell]:
    if body_size <= 0:
        return []
    return [
        cell
        for line in lines
        for cell in line.cells
        if cell.size >= SYSTEM_TITLE_SIZE_RATIO * body_size and not is_value(cell) and id(cell) not in consumed
    ]


def parse_table_page(lines: list[Line]) -> list[PriceRow]:
    anchors, consumed = table_anchors(lines)
    body_size = body_text_size(lines)
    dollar_rows = [dollar_row(lines, anchor, body_size) for anchor in anchors]
    banners = banner_cells(lines, body_size, consumed)
    table_rows, lone_cells = parse_table_lines(lines, consumed | {id(cell) for cell in banners})
    offers = inline_offer_rows(lone_cells + banners)
    return table_rows + [row for row in dollar_rows if row is not None] + offers


@dataclass
class Anchor:
    line: Line
    start: float
    end: float
    price: float | None
    labels: list[Cell] = field(default_factory=list)

    @property
    def left(self) -> float:
        return min([self.start, *(label.x0 for label in self.labels)])


def dollar_anchor(line: Line, index: int) -> tuple[Anchor, set[int]] | None:
    cell = line.cells[index]
    if cell.text == DOLLAR and index + 1 < len(line.cells):
        amount_cell = line.cells[index + 1]
        amount = parse_amount(amount_cell.text)
        if amount is not None and amount_cell.x0 - cell.x1 <= MAX_DOLLAR_GAP:
            anchor = Anchor(line, cell.x0, amount_cell.x1, valid_price(amount))
            return anchor, {index, index + 1}
    if cell.text.startswith(DOLLAR) and len(cell.text) > 1:
        amount = parse_amount(cell.text)
        if amount is not None:
            return Anchor(line, cell.x0, cell.x1, valid_price(amount)), {index}
    return None


def anchors_with_cells(line: Line) -> list[tuple[Anchor, set[int]]]:
    found: list[tuple[Anchor, set[int]]] = []
    used: set[int] = set()
    for index in range(len(line.cells)):
        if index in used:
            continue
        anchor = dollar_anchor(line, index)
        if anchor is not None:
            found.append(anchor)
            used |= anchor[1]
    return found


def line_anchors(line: Line) -> tuple[list[Anchor], set[int]]:
    found = anchors_with_cells(line)
    used = set().union(*(cells for _, cells in found)) if found else set()
    return [anchor for anchor, _ in found], used


def is_card_layout(lines: list[Line]) -> bool:
    anchors = sum(len(anchors_with_cells(line)) for line in lines)
    bare_amounts = sum(
        1 for line in lines for cell in line.cells if parse_amount(cell.text) is not None
    )
    return anchors >= MIN_CARD_ANCHORS and anchors >= CARD_ANCHOR_SHARE * (bare_amounts - anchors)


@dataclass
class CardPage:
    lines: list[Line]
    anchors: list[Anchor]
    consumed: set[int]
    row_pitch: float
    body_size: float


def label_left_of(line: Line, anchor: Anchor, used: set[int]) -> int | None:
    candidates = [
        index
        for index, cell in enumerate(line.cells)
        if index not in used
        and cell.x1 <= anchor.start + 2
        and anchor.start - cell.x1 <= MAX_LABEL_GAP
        and not is_tag(cell)
    ]
    return max(candidates, key=lambda index: line.cells[index].x1) if candidates else None


def unavailable_labels(line: Line, used: set[int]) -> set[int]:
    consumed = set()
    for index, cell in enumerate(line.cells):
        if index in used or not is_placeholder(cell.text) or index == 0:
            continue
        consumed.add(index)
        previous = index - 1
        if previous not in used and cell.x0 - line.cells[previous].x1 <= MAX_LABEL_GAP:
            consumed.add(previous)
    return consumed


def collect_anchors(lines: list[Line]) -> tuple[list[Anchor], set[int]]:
    anchors: list[Anchor] = []
    consumed: set[int] = set()
    for line in lines:
        found, used = line_anchors(line)
        for anchor in found:
            label = label_left_of(line, anchor, used)
            if label is not None:
                used.add(label)
                anchor.labels.append(line.cells[label])
        used |= unavailable_labels(line, used)
        consumed |= {id(line.cells[index]) for index in used}
        anchors.extend(found)
    return anchors, consumed


def line_pitch(lines: list[Line]) -> float:
    gaps = [later.middle - earlier.middle for earlier, later in zip(lines, lines[1:])]
    return statistics.median(gaps) if gaps else DEFAULT_ROW_PITCH


def is_short_label(cell: Cell) -> bool:
    return len(cell.text.split()) <= MAX_SPLIT_LABEL_WORDS and not is_value(cell)


def adopt_split_labels(page: CardPage) -> None:
    reach = SPLIT_LABEL_PITCHES * page.row_pitch
    for anchor in page.anchors:
        if anchor.labels:
            continue
        for line in page.lines:
            if line.index == anchor.line.index or abs(line.middle - anchor.line.middle) > reach:
                continue
            for cell in line.cells:
                beside = cell.x1 <= anchor.start + 2 and anchor.start - cell.x1 <= MAX_LABEL_GAP
                if beside and id(cell) not in page.consumed and is_short_label(cell):
                    anchor.labels.append(cell)
                    page.consumed.add(id(cell))


def within_column(cell: Cell, left: float, right: float) -> bool:
    return left - TITLE_SLACK <= cell.center <= right + TITLE_SLACK


def title_lines(page: CardPage, anchor: Anchor) -> list[str]:
    left, right = anchor.left, anchor.end
    max_gap = TITLE_GAP_PITCHES * page.row_pitch
    titles: list[str] = []
    last_middle = anchor.line.middle
    for line in reversed(page.lines[: anchor.line.index]):
        if last_middle - line.middle > max_gap:
            break
        in_column = [cell for cell in line.cells if within_column(cell, left, right)]
        if not in_column:
            continue
        if any(id(cell) in page.consumed for cell in in_column):
            if titles:
                break
            last_middle = line.middle
            continue
        texts = [cell.text for cell in in_column if not is_tag(cell)]
        if texts:
            titles.insert(0, " ".join(texts))
            last_middle = line.middle
    return titles


def card_product(titles: list[str], labelled: bool) -> str | None:
    if not titles:
        return None
    if len(titles) > MAX_TITLE_LINES or not labelled:
        return titles[0]
    return " ".join(titles)


def card_title(page: CardPage, anchor: Anchor) -> str | None:
    if not anchor.labels:
        system = system_title(page.lines, anchor, page.body_size, CARD_SYSTEM_REACH)
        if system is not None:
            return system.text
    return card_product(title_lines(page, anchor), bool(anchor.labels))


def card_rows(page: CardPage, anchor: Anchor) -> list[PriceRow]:
    if anchor.price is None:
        return []
    product = card_title(page, anchor)
    if product is None:
        return []
    variants = [label.text for label in anchor.labels] or [None]
    return [PriceRow(product=product, variant=variant, price_sgd=anchor.price) for variant in variants]


def inline_offer_rows(cells: list[Cell]) -> list[PriceRow]:
    rows = []
    for cell in cells:
        for match in INLINE_OFFER.finditer(cell.text):
            price = valid_price(parse_amount(match.group(2) + (match.group(3) or "")))
            product = match.group(1).strip()
            if price is not None and product:
                rows.append(PriceRow(product=product, price_sgd=price))
    return rows


def parse_card_lines(lines: list[Line]) -> list[PriceRow]:
    anchors, consumed = collect_anchors(lines)
    page = CardPage(lines, anchors, consumed, line_pitch(lines), body_text_size(lines))
    adopt_split_labels(page)
    rows = [row for anchor in anchors for row in card_rows(page, anchor)]
    loose = [cell for line in lines for cell in line.cells if id(cell) not in page.consumed]
    return rows + inline_offer_rows(loose)
