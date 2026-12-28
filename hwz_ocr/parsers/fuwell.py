import re
from dataclasses import dataclass, field

from hwz_ocr.parsers.bundles import (
    BundleState,
    BundleTable,
    blank_header,
    header_title,
    parse_bundle_page,
)
from hwz_ocr.parsers.price_columns import Segment
from hwz_ocr.schema import PriceRow

MARGIN_COLUMN = 12
MAX_MARGIN_NOISE_LENGTH = 5
MAX_MARGIN_PREFIX_LENGTH = 3
TIER_LINE = re.compile(r"M/B((?:\s+(?:Ultra\s\d|R\d|i\d))+)")
TIER = re.compile(r"Ultra\s\d|R\d|i\d")
MODEL_LINE = re.compile(r"Price((?:\s+\d{3,5}[A-Z0-9]*(?: (?:Plus|PRO))?)+)")
MODEL = re.compile(r"\d{3,5}[A-Z0-9]*(?: (?:Plus|PRO))?")
CLOCK_LINE = re.compile(r"Alone((?:\s+\d\.\d\s?GHz)+)")
CLOCK = re.compile(r"\d\.\d\s?GHz")


@dataclass
class FuwellBundle(BundleTable):
    tiers: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    clocks: int = 0

    @property
    def cpus(self) -> list[str] | None:
        if not self.models or len(self.tiers) != len(self.models):
            return None
        if self.clocks and self.clocks != len(self.models):
            return None
        return [f"{tier} {model}" for tier, model in zip(self.tiers, self.models, strict=True)]


def is_margin_noise(segment: Segment) -> bool:
    return (
        segment.start < MARGIN_COLUMN
        and len(segment.text) <= MAX_MARGIN_NOISE_LENGTH
        and not any(character.isdigit() for character in segment.text)
    )


def strip_margin_prefix(segment: Segment) -> Segment:
    first_word, _, rest = segment.text.partition(" ")
    if not rest or segment.start >= MARGIN_COLUMN or len(first_word) > MAX_MARGIN_PREFIX_LENGTH:
        return segment
    if any(character.isdigit() for character in first_word):
        return segment
    if not (first_word.islower() or len(first_word) == 1):
        return segment
    return Segment(segment.start + len(first_word) + 1, segment.end, rest)


def drop_margin_noise(segments: list[Segment]) -> list[Segment]:
    if segments and is_margin_noise(segments[0]):
        segments = segments[1:]
    if segments and not segments[0].is_value:
        segments = [strip_margin_prefix(segments[0]), *segments[1:]]
    return segments


def start_bundle(state: BundleState, line: str, match: re.Match) -> None:
    title = header_title(line, match)
    if title is None:
        return
    title = strip_margin_prefix(title)
    tiers = [" ".join(tier.split()) for tier in TIER.findall(match.group(1))]
    state.replace_bundle(FuwellBundle(match.start(), title.start, title.text, tiers=tiers))


def read_bundle_headers(state: BundleState, line: str) -> str:
    for match in TIER_LINE.finditer(line):
        start_bundle(state, line, match)
        line = blank_header(line, match)
    for match in MODEL_LINE.finditer(line):
        table = state.bundle_near(match.start())
        if table is not None:
            table.models = MODEL.findall(match.group(1))
        line = blank_header(line, match)
    for match in CLOCK_LINE.finditer(line):
        table = state.bundle_near(match.start())
        if table is not None:
            table.clocks = len(CLOCK.findall(match.group(1)))
        line = blank_header(line, match)
    return line


def parse_rows(layout_text: str) -> list[PriceRow]:
    return parse_bundle_page(layout_text, read_bundle_headers, drop_margin_noise)
