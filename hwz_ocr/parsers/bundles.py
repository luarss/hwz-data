import re
from collections.abc import Callable
from dataclasses import dataclass, field

from hwz_ocr.extract_text import parse_price
from hwz_ocr.parsers.price_columns import (
    ColumnState,
    Group,
    Segment,
    blank,
    build_groups,
    find_capacity_headers,
    handle_group,
    has_ocr_artifacts,
    is_product_name,
    split_segments,
    title_before,
    value_kind,
)
from hwz_ocr.schema import PriceRow

NAME_COLUMN_SLACK = 4
KEYWORD_COLUMN_SLACK = 6


@dataclass
class BundleTable:
    keyword_column: int
    name_column: int
    title: str

    @property
    def cpus(self) -> list[str] | None:
        raise NotImplementedError


@dataclass
class BundleState(ColumnState):
    bundles: list[BundleTable] = field(default_factory=list)

    def bundle_near(self, column: int) -> BundleTable | None:
        near = [
            table
            for table in self.bundles
            if abs(table.keyword_column - column) <= KEYWORD_COLUMN_SLACK
        ]
        return near[-1] if near else None

    def replace_bundle(self, table: BundleTable) -> None:
        self.bundles = [
            other
            for other in self.bundles
            if abs(other.keyword_column - table.keyword_column) > KEYWORD_COLUMN_SLACK
        ]
        self.bundles.append(table)

    def bundle_for(self, group: Group) -> BundleTable | None:
        if group.name is None or not is_product_name(group.name.text):
            return None
        for table in reversed(self.bundles):
            if abs(table.name_column - group.name.start) > NAME_COLUMN_SLACK:
                continue
            cpus = table.cpus
            if cpus is not None and len(group.values) == len(cpus) + 1:
                return table
        return None


def header_title(line: str, match: re.Match) -> Segment | None:
    title = title_before(line, match.start())
    if title is None or line[title.end : match.start()].strip():
        return None
    return title


def blank_header(line: str, match: re.Match) -> str:
    title = header_title(line, match)
    start = title.start if title is not None else match.start()
    return blank(line, start, match.end())


def bundle_rows(table: BundleTable, group: Group) -> list[PriceRow]:
    rows = []
    cpus: list[str | None] = [None, *table.cpus]
    for value, cpu in zip(group.values, cpus, strict=True):
        if value_kind(value.text) != "price":
            continue
        price = parse_price(value.text)
        if price is not None:
            rows.append(
                PriceRow(
                    category=table.title,
                    product=group.name.text,
                    bundle_cpu=cpu,
                    price_sgd=price,
                )
            )
    return rows


def is_capacity_item(state: BundleState, group: Group) -> bool:
    if group.name is None or not group.values:
        return False
    table = state.table_for(group.values, group.line)
    return table is not None and abs(table.title.start - group.name.start) <= NAME_COLUMN_SLACK


def handle_line(
    state: BundleState,
    line_index: int,
    line: str,
    read_headers: Callable[[BundleState, str], str],
    clean_segments: Callable[[list[Segment]], list[Segment]],
) -> None:
    line = read_headers(state, line)
    tables, line = find_capacity_headers(line, line_index)
    for table in tables:
        state.add_table(table)
    for group in build_groups(line_index, clean_segments(split_segments(line))):
        bundle = None if is_capacity_item(state, group) else state.bundle_for(group)
        if bundle is not None:
            state.rows.extend(bundle_rows(bundle, group))
        else:
            handle_group(state, group)


def keep_segments(segments: list[Segment]) -> list[Segment]:
    return segments


def parse_bundle_page(
    layout_text: str,
    read_headers: Callable[[BundleState, str], str],
    clean_segments: Callable[[list[Segment]], list[Segment]] = keep_segments,
) -> list[PriceRow]:
    if has_ocr_artifacts(layout_text):
        return []
    state = BundleState()
    for line_index, line in enumerate(layout_text.splitlines()):
        handle_line(state, line_index, line, read_headers, clean_segments)
    return state.rows
