import re
from dataclasses import dataclass, field

from hwz_ocr.extract_text import (
    Cell,
    category_for,
    is_header_like,
    parse_price,
    remember_header,
    rows_from_price_pair,
    split_price_pair,
)
from hwz_ocr.schema import PriceRow

SEGMENT = re.compile(r"\S+(?: \S+)*")
PRICE_TOKEN = re.compile(r"^\$?(?:\d{1,3}(?:,\d{3})+|\d{1,5})(?:\.\d{1,2})?\*?$")
DASH_TOKEN = re.compile(r"^[-–—]+$")
ASK_TOKEN = re.compile(r"^ask$", re.IGNORECASE)
SLASH_ALTERNATIVE = re.compile(r"(?<![^\s(])([^/\s()]+) ?/ ?([^/\s()]+)(?![^\s)])")
PAIR_TOKEN = re.compile(r"^\d{2,5} ?/ ?\d{2,5}\*?$")
PRICE_WORD = re.compile(r"\$?\d{2,5}(?:\.\d{1,2})?\*?")
WORD = re.compile(r"\S+")
UNIT_WORDS = frozenset(
    {
        "x",
        "gb",
        "tb",
        "mb",
        "mm",
        "days",
        "day",
        "months",
        "month",
        "years",
        "year",
        "yrs",
        "pcs",
        "pack",
        "w",
        "hz",
        "ports",
        "port",
        "bay",
        "bays",
        "units",
        "unit",
        "fans",
    }
)
CAPACITY_LABEL = re.compile(r"\d+(?:x\d+)?\s?[GT]B", re.IGNORECASE)
CAPACITY_RUN = re.compile(r"(?:\(?\d+(?:x\d+)?\s?[GT]B\)?\s{0,8}){2,}", re.IGNORECASE)
OCR_ARTIFACT = re.compile(r"[{}•\\~]")
MAX_OCR_ARTIFACTS = 4
FOOTER_WORDS = ("www.", "http", "@", "visit us", "page ")
MIN_PRODUCT_LETTERS = 3
NAME_JOIN_GAP = 5
VALUE_RUN_GAP = 24
TABLE_SLACK = 8
MAX_LABEL_DISTANCE = 3
STALE_TABLE_LINES = 6
PENDING_NAME_LINES = 2
EXACT_POSITION_GAP = 3
MIN_INNER_PRICE_RUN = 2


@dataclass(frozen=True)
class Segment:
    start: int
    end: int
    text: str
    gap: int = EXACT_POSITION_GAP

    @property
    def is_placed(self) -> bool:
        return self.gap >= EXACT_POSITION_GAP

    @property
    def center(self) -> float:
        return (self.start + self.end) / 2

    @property
    def is_value(self) -> bool:
        return value_kind(self.text) is not None


@dataclass
class Group:
    line: int
    name: Segment | None
    values: list[Segment] = field(default_factory=list)


@dataclass
class CapacityTable:
    title: Segment
    labels: list[str]
    centers: list[float]
    placed: list[bool]
    start: int
    end: int
    last_line: int
    interrupted_line: int = -1

    @property
    def interrupted(self) -> bool:
        return self.interrupted_line > self.last_line

    def covers(self, column: float) -> bool:
        return self.start - TABLE_SLACK <= column <= self.end + TABLE_SLACK


def value_kind(text: str) -> str | None:
    if PRICE_TOKEN.match(text):
        return "price"
    if DASH_TOKEN.match(text):
        return "dash"
    if ASK_TOKEN.match(text):
        return "ask"
    if PAIR_TOKEN.match(text):
        return "pair"
    return None


def has_ocr_artifacts(layout_text: str) -> bool:
    return len(OCR_ARTIFACT.findall(layout_text)) > MAX_OCR_ARTIFACTS


def is_price_word(text: str) -> bool:
    return PRICE_WORD.fullmatch(text) is not None and parse_price(text) is not None


def is_name_word(text: str) -> bool:
    return any(character.isalpha() for character in text) and text.lower() not in UNIT_WORDS


def words_of(segment: Segment) -> list[Segment]:
    return [
        Segment(
            segment.start + match.start(),
            segment.start + match.end(),
            match.group(),
            segment.gap if match.start() == 0 else 1,
        )
        for match in WORD.finditer(segment.text)
    ]


def price_run_end(words: list[Segment], index: int) -> int:
    end = index
    while end < len(words) and is_price_word(words[end].text):
        end += 1
    return end


def splits_price_run(run: list[Segment], follower: Segment | None, leading: bool) -> bool:
    if not run:
        return False
    if follower is None:
        return leading
    if not is_name_word(follower.text):
        return False
    return leading or len(run) >= MIN_INNER_PRICE_RUN


def merge_words(words: list[Segment]) -> list[Segment]:
    if not words:
        return []
    text = " ".join(word.text for word in words)
    return [Segment(words[0].start, words[-1].end, text, words[0].gap)]


def split_price_runs(segment: Segment) -> list[Segment]:
    words = words_of(segment)
    pieces: list[Segment] = []
    name_words: list[Segment] = []
    index = 0
    while index < len(words):
        end = price_run_end(words, index)
        run = words[index:end]
        follower = words[end] if end < len(words) else None
        if splits_price_run(run, follower, leading=not name_words):
            pieces.extend(merge_words(name_words))
            pieces.extend(run)
            name_words = []
        else:
            end = max(end, index + 1)
            name_words.extend(words[index:end])
        index = end
    pieces.extend(merge_words(name_words))
    return pieces


def split_segments(line: str) -> list[Segment]:
    segments = []
    previous_end = None
    for match in SEGMENT.finditer(line):
        gap = EXACT_POSITION_GAP if previous_end is None else match.start() - previous_end
        segment = Segment(match.start(), match.end(), match.group(), gap)
        segments.extend(split_price_runs(segment))
        previous_end = match.end()
    return segments


def join_names(first: Segment, second: Segment) -> Segment:
    return Segment(first.start, second.end, f"{first.text} {second.text}", first.gap)


def joins_name(name: Segment, segment: Segment) -> bool:
    return EXACT_POSITION_GAP <= segment.start - name.end <= NAME_JOIN_GAP


def build_groups(line_index: int, segments: list[Segment]) -> list[Group]:
    groups: list[Group] = []
    current: Group | None = None
    for segment in segments:
        if not segment.is_value:
            if (
                current
                and current.name
                and not current.values
                and joins_name(current.name, segment)
            ):
                current.name = join_names(current.name, segment)
            else:
                current = Group(line_index, segment)
                groups.append(current)
        elif current is None or (
            current.values and segment.start - current.values[-1].end > VALUE_RUN_GAP
        ):
            current = Group(line_index, None, [segment])
            groups.append(current)
        else:
            current.values.append(segment)
    return groups


def blank(line: str, start: int, end: int) -> str:
    return line[:start] + " " * (end - start) + line[end:]


def spaces_before(line: str, column: int) -> int:
    before = line[:column]
    return len(before) - len(before.rstrip())


def label_positions(line: str, run: str, offset: int) -> tuple[list[str], list[float], list[bool]]:
    labels, centers, placed = [], [], []
    for match in CAPACITY_LABEL.finditer(run):
        labels.append(match.group().replace(" ", "").upper())
        centers.append(offset + (match.start() + match.end()) / 2)
        start = offset + match.start()
        if line[start - 1 : start] == "(":
            start -= 1
        placed.append(start == 0 or spaces_before(line, start) >= EXACT_POSITION_GAP)
    return labels, centers, placed


def title_before(line: str, column: int) -> Segment | None:
    segments = [segment for segment in split_segments(line[:column]) if not segment.is_value]
    return segments[-1] if segments else None


def find_capacity_headers(line: str, line_index: int) -> tuple[list[CapacityTable], str]:
    tables = []
    for match in CAPACITY_RUN.finditer(line):
        run = match.group().rstrip()
        title = title_before(line, match.start())
        if title is None or line[title.end : match.start()].strip():
            continue
        labels, centers, placed = label_positions(line, run, match.start())
        tables.append(
            CapacityTable(
                title=title,
                labels=labels,
                centers=centers,
                placed=placed,
                start=match.start(),
                end=match.start() + len(run),
                last_line=line_index,
            )
        )
    for table in tables:
        line = blank(line, table.start, table.end)
    return tables, line


def is_product_name(text: str) -> bool:
    lowered = text.lower()
    if any(word in lowered for word in FOOTER_WORDS):
        return False
    return sum(character.isalpha() for character in text) >= MIN_PRODUCT_LETTERS


def strip_label(label: str) -> str:
    return label.strip("()")


def ordered_labels(table: CapacityTable, values: list[Segment]) -> list[str] | None:
    if len(values) == len(table.labels):
        return list(table.labels)
    return None


def nearest_label(table: CapacityTable, value: Segment) -> int | None:
    if not value.is_placed:
        return None
    distances = [abs(center - value.center) for center in table.centers]
    best = min(range(len(distances)), key=distances.__getitem__)
    if distances[best] > MAX_LABEL_DISTANCE or not table.placed[best]:
        return None
    return best


def positioned_labels(table: CapacityTable, values: list[Segment]) -> list[str] | None:
    indices = [nearest_label(table, value) for value in values]
    if any(index is None for index in indices):
        return None
    if indices != sorted(set(indices)):
        return None
    return [table.labels[index] for index in indices]


def matrix_rows(
    name: str, values: list[Segment], labels: list[str], category: str | None
) -> list[PriceRow]:
    rows = []
    for value, label in zip(values, labels, strict=True):
        if value_kind(value.text) != "price":
            continue
        price = parse_price(value.text)
        if price is not None:
            rows.append(
                PriceRow(
                    category=category, product=name, variant=strip_label(label), price_sgd=price
                )
            )
    return rows


@dataclass
class ColumnState:
    headers: dict[int, str] = field(default_factory=dict)
    tables: list[CapacityTable] = field(default_factory=list)
    pending_names: list[Group] = field(default_factory=list)
    rows: list[PriceRow] = field(default_factory=list)

    def add_table(self, table: CapacityTable) -> None:
        self.tables = [
            other
            for other in self.tables
            if other.end + TABLE_SLACK < table.start or other.start - TABLE_SLACK > table.end
        ]
        self.tables.append(table)

    def table_for(self, values: list[Segment], line_index: int) -> CapacityTable | None:
        first = values[0].center
        live = [
            table
            for table in self.tables
            if line_index - table.last_line <= STALE_TABLE_LINES and table.covers(first)
        ]
        if not live:
            return None
        return min(live, key=lambda table: abs(table.start - first))

    def pending_name_for(self, table: CapacityTable, line_index: int) -> Group | None:
        candidates = [
            group
            for group in self.pending_names
            if 1 <= line_index - group.line <= PENDING_NAME_LINES
            and table.title.start - TABLE_SLACK * 2 <= group.name.start < table.start
        ]
        if not candidates:
            return None
        chosen = candidates[-1]
        self.pending_names.remove(chosen)
        return chosen


def labels_for(table: CapacityTable, group: Group) -> list[str] | None:
    ordered = ordered_labels(table, group.values)
    if ordered is not None:
        return ordered
    return positioned_labels(table, group.values)


def is_continuation(group: Group) -> bool:
    return group.name is None or len(group.name.text.split()) == 1


def emit_matrix_group(state: ColumnState, table: CapacityTable, group: Group) -> None:
    name = group.name
    if is_continuation(group):
        pending = state.pending_name_for(table, group.line)
        if pending is not None:
            name = pending.name if name is None else join_names(pending.name, name)
    if name is None or not is_product_name(name.text):
        return
    table.last_line = group.line
    labels = labels_for(table, group)
    if labels is None:
        return
    category = table.title.text
    state.rows.extend(matrix_rows(name.text, group.values, labels, category))


def name_alternatives(name: str) -> tuple[str, str] | None:
    candidates = SLASH_ALTERNATIVE.findall(name)
    numbered = [pair for pair in candidates if all(has_digit(part) for part in pair)]
    if len(numbered) == 1:
        return numbered[0]
    if len(candidates) == 1:
        return candidates[0]
    return None


def has_digit(text: str) -> bool:
    return any(character.isdigit() for character in text)


def pair_rows(name: Segment, value: str, category: str | None) -> list[PriceRow]:
    rows = rows_from_price_pair(Cell(name.start, name.text), value, category)
    if rows:
        return rows
    prices = split_price_pair(value)
    alternatives = name_alternatives(name.text)
    if prices is None or alternatives is None:
        return []
    return [
        PriceRow(category=category, product=name.text, variant=variant, price_sgd=price)
        for variant, price in zip(alternatives, prices, strict=True)
    ]


def emit_simple_group(state: ColumnState, group: Group) -> None:
    if len(group.values) != 1 or not is_product_name(group.name.text):
        return
    value = group.values[0].text
    category = category_for(state.headers, group.name.start)
    kind = value_kind(value)
    if kind == "pair":
        state.rows.extend(pair_rows(group.name, value, category))
        return
    price = parse_price(value) if kind == "price" else None
    if price is not None:
        state.rows.append(PriceRow(category=category, product=group.name.text, price_sgd=price))


def remember_name_only(state: ColumnState, group: Group) -> None:
    state.pending_names.append(group)
    if is_lone_capacity_label(group.name.text):
        drop_tables_under(state, group.name.center)
    elif is_section_title(group.name.text):
        mark_interrupted(state, group)
    cell = Cell(group.name.start, group.name.text)
    if is_header_like(cell):
        remember_header(state.headers, cell)


def is_section_title(text: str) -> bool:
    return not any(character.isdigit() for character in text)


def is_lone_capacity_label(text: str) -> bool:
    return CAPACITY_LABEL.fullmatch(text.strip("()")) is not None


def drop_tables_under(state: ColumnState, column: float) -> None:
    state.tables = [table for table in state.tables if not table.covers(column)]


def mark_interrupted(state: ColumnState, group: Group) -> None:
    for table in state.tables:
        if table.title.start - TABLE_SLACK * 2 <= group.name.start < table.start:
            table.interrupted_line = group.line


def handle_group(state: ColumnState, group: Group) -> None:
    if not group.values:
        remember_name_only(state, group)
        return
    table = state.table_for(group.values, group.line)
    if table is not None and table.interrupted and not is_continuation(group):
        state.tables.remove(table)
        table = None
    if table is not None:
        emit_matrix_group(state, table, group)
    elif group.name is not None:
        emit_simple_group(state, group)
