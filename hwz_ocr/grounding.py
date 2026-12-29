import re
import string
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import islice

from hwz_ocr.capacity_columns import capacity_entries
from hwz_ocr.schema import PriceRow

CELL = re.compile(r"\S+(?: \S+)*")
WORD = re.compile(r"\S+")
NUMBER_CELL = re.compile(r"^\(?(?:S?\$)?(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?\)?\*?$")
SLASH_PRICES = re.compile(r"(?<![\w/.])([1-9]\d{1,4}(?:/[1-9]\d{1,4})+)(?![\w/.])")
TRAILING_PRICE = re.compile(r"\S\s(\d{2,5}(?:\.\d{1,2})?)$")
SLASH_SPEC = re.compile(
    r"\s*(?:mm|cm|m|w|hz|mhz|ghz|gb|tb|mb|rpm|v|ms|in|inch|pin|port|ports|\"|”)\b",
    re.IGNORECASE,
)
INLINE_NUMBER = re.compile(r"[$=]\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?")
SPLIT_DOLLAR = re.compile(r"\$ *(\d{1,2}) (\d{1,2}\.\d{2})\b")
SPLIT_CENTS = re.compile(r"\$ +(\d{1,3}) (\.\d{2})\b")
SPACED_DOLLAR = re.compile(r"\$ +(?=\d)")
DOT_LEADER = re.compile(r"\.{3,}|…+")
PUNCTUATION_TABLE = str.maketrans({character: " " for character in string.punctuation + "“”″’"})

CPU_HEADER_RUN = re.compile(r"CPU>((?:\s*\d{3,5}[A-Z0-9]*(?![\w.]))+)")
MIN_NAMED_PRICE_WORDS = 3
CPU_SPEC = re.compile(r"\b(?:\d(?:\.\d+)?\s?GHz|\d{1,2}C/\d{1,2}T)", re.IGNORECASE)
CPU_MODEL = re.compile(r"(?<!\S)\d{3,5}(?:[A-Z][A-Z0-9]{0,2})?(?!\S)")

SPEC_LINES_BELOW = 5
SPEC_COLUMN_SLACK = 2
MIN_HEADER_MODELS = 2
LEADER_BEFORE_NUMBER = re.compile(r"\.{2,}\s*(?=\d)")
COUNTED_UNIT = re.compile(r"(?<![\w.$])\d{1,2}(?= ?(?:bays?|ports?)\b)", re.IGNORECASE)
SPEC_CODE = re.compile(
    r"(?<![\w.])(?:M\.2 +(?=(?:2230|2242|2260|2280|22110) +[A-Za-z•])"
    r"|(?:LP)?DDR\dX? +(?=(?:3200|4800|5200|5600|6000|6400|7500|8000) +[A-Za-z•]))"
)
PRINTED_PRICE = r"(?P<price>\d{1,3}(?:,\d{3})+|\d+(?:\.\d{1,2})?)"
SHORT_LEADER = re.compile(r"(?<= )\.{1,2}(?=\d{2,5}(?:\.\d{1,2})?(?: |$))")
NAME_NUMBER = re.compile(
    r"(?:(?<=[A-Za-z™®] )|(?<=[A-Za-z™®]  ))\d{1,4}(?= {1,2}[A-Za-z])"
)

DOT_LEADER_LAYOUT_MIN_PRICES = 20
NEARBY_LINES = 3
CARD_LINES = 8
LABEL_LINES = 4
LEFT_SLACK = 6
RIGHT_SLACK = 12
NUMBER_RUN_GAP = 30
TEXT_MERGE_GAP = 2
MAX_LABEL_TOKENS = 2
MIN_TOKEN_FRACTION = 0.6
MIN_COMPACT_TOKEN_LENGTH = 3
PARTIAL_TOKEN_WEIGHT = 0.9
FULL_MATCH = 1.0
STACKED_CARD_LINES = 30
PRICE_ONLY_WORDS = frozenset({"srp", "s"})


def tokenize(text: str | None) -> list[str]:
    spelled = (text or "").lower().replace("+", " plus ")
    return spelled.translate(PUNCTUATION_TABLE).split()


def to_value(number: str, decimals: str | None) -> float:
    value = float(number.replace(",", "") + (decimals or ""))
    return int(value) if value == int(value) else round(value, 2)


def right_aligned(replacement: str, original: str) -> str:
    return " " * (len(original) - len(replacement)) + replacement


def prepare_line(line: str) -> str:
    joined = SPLIT_DOLLAR.sub(
        lambda match: right_aligned(f"${match.group(1)}{match.group(2)}", match.group()), line
    )
    whole = SPLIT_CENTS.sub(
        lambda match: right_aligned(f"${match.group(1)}{match.group(2)}", match.group()), joined
    )
    spaced = SPACED_DOLLAR.sub(lambda match: right_aligned("$", match.group()), whole)
    return DOT_LEADER.sub(lambda match: " " * len(match.group()), spaced)


@dataclass
class Block:
    line: int
    start: int
    end: int
    text: str
    text_end: int
    lead: str = ""
    cell_prices: list[float] = field(default_factory=list)
    adopted_prices: list[float] = field(default_factory=list)
    label_prices: list[float] = field(default_factory=list)

    @property
    def owned_prices(self) -> list[float]:
        return self.cell_prices + self.adopted_prices

    def overlaps(self, other: "Block") -> bool:
        return other.start < self.end + RIGHT_SLACK and other.end > self.start - LEFT_SLACK

    def text_overlaps(self, other: "Block") -> bool:
        return (
            other.start < self.text_end + RIGHT_SLACK and other.text_end > self.start - LEFT_SLACK
        )

    def shares_columns(self, other: "Block") -> bool:
        return other.start < self.text_end and other.text_end > self.start

    def covers(self, center: float) -> bool:
        return self.start - LEFT_SLACK <= center <= self.end + RIGHT_SLACK


@dataclass(frozen=True)
class LooseNumber:
    line: int
    center: float
    value: float


@dataclass
class ParsedLayout:
    blocks: list[Block]
    loose_numbers: list[LooseNumber]
    all_numbers: list[LooseNumber]


def starts_new_block(current: Block | None, start: int) -> bool:
    if current is None or current.cell_prices:
        return True
    return start - current.end > TEXT_MERGE_GAP


def attaches_to_block(current: Block | None, start: int) -> bool:
    if current is None:
        return False
    return not current.cell_prices or start - current.end <= NUMBER_RUN_GAP


def blank_header_run(line: str) -> str:
    """Blanks the CPU models listed after a "CPU>" column marker."""
    for match in CPU_HEADER_RUN.finditer(line):
        start, end = match.span(1)
        models = CPU_MODEL.sub(lambda m: " " * len(m.group()), line[start:end])
        line = line[:start] + models + line[end:]
    return line


def sits_above_spec(lines: list[str], index: int, number: re.Match) -> bool:
    """True when the first text under the number, in its own column, is a CPU spec."""
    left = max(number.start() - SPEC_COLUMN_SLACK, 0)
    right = number.end() + SPEC_COLUMN_SLACK
    for line in islice(lines, index + 1, index + 1 + SPEC_LINES_BELOW):
        if line[left:right].strip():
            return any(
                spec.start() < right and spec.end() > left for spec in CPU_SPEC.finditer(line)
            )
    return False


def blank_cpu_models(lines: list[str]) -> list[str]:
    """Blanks header numbers that have a clock speed or core count right below them."""
    cleaned = []
    for index, line in enumerate(lines):
        models = [n for n in CPU_MODEL.finditer(line) if sits_above_spec(lines, index, n)]
        if len(models) >= MIN_HEADER_MODELS:
            for model in [m for m in models if m.group().isdigit()]:
                line = line[: model.start()] + " " * len(model.group()) + line[model.end() :]
        cleaned.append(blank_header_run(line))
    return cleaned


def parse_layout(layout_text: str) -> ParsedLayout:
    parsed = ParsedLayout(blocks=[], loose_numbers=[], all_numbers=[])
    lines = blank_cpu_models(layout_text.splitlines())
    priced_by_leaders = len(LEADER_BEFORE_NUMBER.findall(layout_text)) >= (
        DOT_LEADER_LAYOUT_MIN_PRICES
    )
    for line_index, raw_line in enumerate(lines):
        line = prepare_line(raw_line)
        if priced_by_leaders:
            line = SHORT_LEADER.sub(lambda match: " " * len(match.group()), line)
        name_numbers = (
            {match.start() for match in NAME_NUMBER.finditer(raw_line)} if priced_by_leaders else set()
        )
        name_numbers |= {match.start() for match in COUNTED_UNIT.finditer(line)}
        name_numbers |= {match.end() for match in SPEC_CODE.finditer(raw_line)}
        parse_line(line_index, line, parsed, name_numbers)
    return parsed


@dataclass(frozen=True)
class Piece:
    start: int
    end: int
    text: str


def split_leading_numbers(
    match: re.Match, name_numbers: set[int]
) -> tuple[list[Piece], Piece | None]:
    numbers = []
    for word in WORD.finditer(match.group()):
        if match.start() + word.start() in name_numbers or not NUMBER_CELL.match(word.group()):
            break
        numbers.append(
            Piece(match.start() + word.start(), match.start() + word.end(), word.group())
        )
    rest_offset = numbers[-1].end - match.start() if numbers else 0
    rest = match.group()[rest_offset:].strip()
    if not rest:
        return numbers, None
    return numbers, Piece(match.end() - len(rest), match.end(), rest)


def parse_line(line_index: int, line: str, parsed: ParsedLayout, name_numbers: set[int]) -> None:
    current = None
    for match in CELL.finditer(line):
        numbers, rest = split_leading_numbers(match, name_numbers)
        for number in numbers:
            current = add_cell(line_index, number, current, parsed)
        if rest is not None:
            lead = " ".join(number.text for number in numbers)
            is_name = rest.start in name_numbers
            current = add_cell(line_index, rest, current, parsed, lead, is_name)


def add_cell(
    line_index: int,
    piece: Piece,
    current: Block | None,
    parsed: ParsedLayout,
    lead: str = "",
    is_name: bool = False,
) -> Block | None:
    start, end, text = piece.start, piece.end, piece.text
    if SLASH_PRICES.fullmatch(text):
        for value in slash_values(text):
            current = add_number(line_index, start, end, value, current, parsed)
        return current
    number = None if is_name else NUMBER_CELL.match(text)
    if number is None:
        if starts_new_block(current, start):
            current = Block(line_index, start, end, text, text_end=end, lead=lead)
            parsed.blocks.append(current)
        else:
            current.text += " " + text
            current.end = end
            current.text_end = end
        return current
    value = to_value(number.group(1), number.group(2))
    return add_number(line_index, start, end, value, current, parsed)


def trailing_price(text: str) -> set[float]:
    match = TRAILING_PRICE.search(text)
    return {to_value(match.group(1), None)} if match else set()


def inline_prices(text: str) -> set[float]:
    marked = {to_value(m.group(1), m.group(2)) for m in INLINE_NUMBER.finditer(text)}
    slashed = {
        value
        for m in SLASH_PRICES.finditer(text)
        if not SLASH_SPEC.match(text, m.end())
        for value in slash_values(m.group(1))
    }
    return marked | slashed


def slash_values(text: str) -> list[float]:
    return [float(part) if "." in part else int(part) for part in text.split("/")]


def add_number(
    line_index: int, start: int, end: int, value: float, current: Block | None, parsed: ParsedLayout
) -> Block | None:
    center = (start + end) / 2
    parsed.all_numbers.append(LooseNumber(line_index, center, value))
    if attaches_to_block(current, start):
        current.cell_prices.append(value)
        current.end = end
    else:
        parsed.loose_numbers.append(LooseNumber(line_index, center, value))
    return current


def adopt_loose_numbers(blocks: list[Block], loose_numbers: Iterable[LooseNumber]) -> None:
    for number in loose_numbers:
        above = [
            block
            for block in blocks
            if 1 <= number.line - block.line <= NEARBY_LINES and block.covers(number.center)
        ]
        if above:
            owner = max(
                above,
                key=lambda block: (block.line, -abs((block.start + block.end) / 2 - number.center)),
            )
            owner.adopted_prices.append(number.value)


def is_label(block: Block) -> bool:
    return len(tokenize(block.text)) <= MAX_LABEL_TOKENS and bool(block.owned_prices)


def propagate_label_prices(blocks: list[Block]) -> None:
    for label in [block for block in blocks if is_label(block)]:
        for block in blocks:
            if 1 <= label.line - block.line <= LABEL_LINES and block.text_overlaps(label):
                block.label_prices.extend(label.owned_prices)


@dataclass
class MatchText:
    tokens: set[str]
    compacted: str

    @classmethod
    def of(cls, parts: list[str]) -> "MatchText":
        tokens = tokenize(" ".join(parts))
        return cls(tokens=set(tokens), compacted="".join(tokens))

    def contains(self, token: str) -> bool:
        if token in self.tokens:
            return True
        return len(token) >= MIN_COMPACT_TOKEN_LENGTH and token in self.compacted

    def token_weight(self, token: str) -> float:
        if token in self.tokens:
            return 1.0
        return PARTIAL_TOKEN_WEIGHT if self.contains(token) else 0.0

    def score(self, wanted: list[str]) -> float:
        if not all(self.contains(token) for token in wanted if any(c.isdigit() for c in token)):
            return 0.0
        return sum(self.token_weight(token) for token in wanted) / len(wanted)


class SourceLayout:
    def __init__(self, layout_text: str):
        parsed = parse_layout(layout_text)
        self.blocks = parsed.blocks
        adopt_loose_numbers(self.blocks, parsed.loose_numbers)
        propagate_label_prices(self.blocks)
        self.loose_by_line: dict[int, list[LooseNumber]] = {}
        for number in parsed.loose_numbers:
            self.loose_by_line.setdefault(number.line, []).append(number)
        self.numbers_by_line: dict[int, list[LooseNumber]] = {}
        for number in parsed.all_numbers:
            self.numbers_by_line.setdefault(number.line, []).append(number)
        self.line_indices: dict[int, list[int]] = {}
        for index, block in enumerate(self.blocks):
            self.line_indices.setdefault(block.line, []).append(index)
        self.consumer: dict[int, int] = {}
        prefixes = [self.prefix(index) for index in range(len(self.blocks))]
        self.own_texts = [
            MatchText.of([other.text for other in prefix] + [block.lead, block.text])
            for block, prefix in zip(self.blocks, prefixes)
        ]
        self.wrapped_texts = [
            MatchText.of(
                [other.text for other in prefix]
                + [block.lead, block.text]
                + self.wrapped_lines(block)
            )
            for block, prefix in zip(self.blocks, prefixes)
        ]
        self.own_tokens = [set(tokenize(block.text)) for block in self.blocks]
        self.nearby_prices = [self.prices_near(block) for block in self.blocks]
        self.prefix_members: dict[int, set[int]] = {}
        for member, owner in self.consumer.items():
            self.prefix_members.setdefault(owner, set()).add(member)
        self.eligible = [
            index
            for index in range(len(self.blocks))
            if self.nearby_prices[index] or index in self.consumer
        ]
        self.candidate_cache: dict[tuple[str, str | None], list[int]] = {}
        self.stacked_cards = self.build_stacked_cards()
        self.lines = layout_text.splitlines()
        prepared = [prepare_line(line) for line in self.lines]
        self.columns = [
            (MatchText.of([header]), tokenize(capacity), price)
            for header, capacity, price in capacity_entries(prepared)
        ]

    @property
    def has_prices(self) -> bool:
        return any(block.owned_prices for block in self.blocks)

    def prefix(self, index: int) -> list[Block]:
        block = self.blocks[index]
        if not block.cell_prices:
            return []
        prefix = []
        earlier = [
            other_index
            for other_index in self.line_indices[block.line]
            if self.blocks[other_index].end <= block.start
        ]
        for other_index in reversed(earlier):
            if self.blocks[other_index].cell_prices:
                break
            prefix.insert(0, self.blocks[other_index])
            self.consumer.setdefault(other_index, index)
        return prefix

    def wrapped_lines(self, block: Block) -> list[str]:
        neighbours = [
            self.blocks[index]
            for line in (block.line - 1, block.line + 1)
            for index in self.line_indices.get(line, [])
        ]
        return [other.lead + " " + other.text for other in neighbours if block.text_overlaps(other)]

    def prices_near(self, block: Block) -> set[float]:
        prices = set(block.owned_prices) | set(block.label_prices) | inline_prices(block.text)
        if block.cell_prices:
            return prices
        prices.update(trailing_price(block.text))
        for offset in range(1, NEARBY_LINES + 1):
            prices.update(self.covered_numbers(block, block.line + offset))
        if prices:
            return prices
        return self.wrapped_inline_prices(block) or self.first_price_line_below(block)

    def covered_numbers(self, block: Block, line: int) -> set[float]:
        return {
            number.value
            for number in self.numbers_by_line.get(line, [])
            if block.covers(number.center)
        }

    def column_blocks(self, block: Block, line: int) -> list[Block]:
        return [
            self.blocks[index]
            for index in self.line_indices.get(line, [])
            if block.shares_columns(self.blocks[index])
        ]

    def wrapped_inline_prices(self, block: Block) -> set[float]:
        for line in range(block.line + 1, block.line + NEARBY_LINES + 1):
            below = self.column_blocks(block, line)
            if any(other.cell_prices for other in below):
                return set()
            for other in below:
                found = inline_prices(other.text)
                if found:
                    return found
        return set()

    def first_price_line_below(self, block: Block) -> set[float]:
        for line in range(block.line + NEARBY_LINES + 1, block.line + CARD_LINES + 1):
            if any(other.cell_prices for other in self.column_blocks(block, line)):
                return set()
            found = {
                number.value
                for number in self.loose_by_line.get(line, [])
                if block.covers(number.center)
            }
            if found:
                return found
        return set()

    def match_scores(self, wanted: list[str], texts: list[MatchText]) -> dict[int, float]:
        required = [token for token in wanted if any(c.isdigit() for c in token)]
        return {
            index: texts[index].score(wanted)
            for index in self.eligible
            if all(token in texts[index].compacted for token in required)
        }

    def candidates(self, product: str, variant: str | None = None) -> list[int]:
        key = (product, variant)
        if key not in self.candidate_cache:
            self.candidate_cache[key] = self.best_matches(tokenize(product), tokenize(variant))
        return self.candidate_cache[key]

    def best_matches(self, wanted: list[str], variant: list[str]) -> list[int]:
        if not wanted:
            return []
        scores = self.match_scores(wanted, self.own_texts)
        if max(scores.values(), default=0.0) < FULL_MATCH:
            for index, score in self.match_scores(wanted, self.wrapped_texts).items():
                scores[index] = max(score, scores.get(index, 0.0))
        best = max(scores.values(), default=0.0)
        if best < MIN_TOKEN_FRACTION:
            return []
        described = set(wanted) | set(variant)
        tied = [index for index, score in scores.items() if score == best]
        extras = {index: len(self.own_tokens[index] - described) for index in tied}
        exact = [index for index in tied if extras[index] == 0]
        chosen = exact or tied
        return sorted({member for index in chosen for member in self.chain(index)})

    def chain(self, index: int) -> set[int]:
        head = self.consumer.get(index, index)
        return {head} | self.prefix_members.get(head, set())

    def is_price_only(self, block: Block) -> bool:
        words = set(tokenize(re.sub(r"[\d.,$]+", " ", block.text)))
        return words <= PRICE_ONLY_WORDS

    def price_only_units(self) -> list[tuple[int, float, set[float]]]:
        """Lines (or line segments) that hold nothing but prices: (line, center, prices)."""
        units = []
        for index, block in enumerate(self.blocks):
            if self.nearby_prices[index] and self.is_price_only(block):
                units.append((block.line, (block.start + block.end) / 2, self.nearby_prices[index]))
        for line, numbers in self.loose_by_line.items():
            on_line = [self.blocks[index] for index in self.line_indices.get(line, [])]
            for number in numbers:
                if not any(block.covers(number.center) for block in on_line):
                    units.append((line, number.center, {number.value}))
        return units

    def build_stacked_cards(self) -> list[tuple[MatchText, set[float]]]:
        """Cards whose name sits on the lines above a price-only line.

        The text above a price-only line, in the same column and down to the previous
        price-only line there, is that card's name.
        """
        units = self.price_only_units()
        cards = []
        for line, center, prices in units:
            row_centers = [c for other, c, _ in units if abs(other - line) <= 1 and c != center]
            below = [c for c in row_centers if c < center]
            above_centers = [c for c in row_centers if c > center]
            low = (max(below) + center) / 2 if below else float("-inf")
            high = (min(above_centers) + center) / 2 if above_centers else float("inf")
            closed_above = {other for other, c, _ in units if low <= c < high}
            parts: list[str] = []
            for above in range(line - 1, line - STACKED_CARD_LINES - 1, -1):
                if above in closed_above:
                    break
                column = [
                    self.blocks[index]
                    for index in self.line_indices.get(above, [])
                    if self.blocks[index].covers(center)
                    or low <= (self.blocks[index].start + self.blocks[index].end) / 2 < high
                ]
                parts = [block.text for block in column] + parts
            if parts:
                cards.append((MatchText.of(parts), prices))
        return cards

    def stacked_grounded(self, row: PriceRow) -> bool:
        wanted = tokenize(row.product)
        if not wanted:
            return False
        return any(
            row.price_sgd in prices and card.score(wanted) >= FULL_MATCH
            for card, prices in self.stacked_cards
        )

    def named_price_grounded(self, row: PriceRow) -> bool:
        """The full product name is printed with the price directly after it."""
        words = row.product.split()
        if len(words) < MIN_NAMED_PRICE_WORDS:
            return False
        name = r"\s+".join(map(re.escape, words))
        printed = re.compile(rf"(?<!\w){name}\s+(?:PROMO\s+)?\$?{PRINTED_PRICE}(?![\w/]|[.,]\d)")
        variant = set(tokenize(row.variant))
        return any(
            float(match.group("price").replace(",", "")) == row.price_sgd
            and variant <= set(tokenize(line))
            for line in blank_cpu_models(self.lines)
            for match in printed.finditer(line)
        )

    def column_grounded(self, row: PriceRow) -> bool:
        wanted = tokenize(row.product)
        variant = tokenize(row.variant)
        if not wanted or not variant:
            return False
        return any(
            price == row.price_sgd and capacity == variant and header.score(wanted) >= FULL_MATCH
            for header, capacity, price in self.columns
        )

    def is_grounded(self, row: PriceRow) -> bool:
        return any(
            row.price_sgd in self.nearby_prices[index]
            for index in self.candidates(row.product, row.variant)
        ) or (
            self.stacked_grounded(row)
            or self.column_grounded(row)
            or self.named_price_grounded(row)
        )


def ungrounded_rows(rows: list[PriceRow], layout_text: str) -> list[PriceRow]:
    source = SourceLayout(layout_text)
    return [row for row in rows if not source.is_grounded(row)]
