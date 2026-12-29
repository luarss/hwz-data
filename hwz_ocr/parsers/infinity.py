import re
from dataclasses import dataclass, field

from hwz_ocr.parsers.bundles import (
    BundleState,
    BundleTable,
    blank_header,
    header_title,
    parse_bundle_page,
)
from hwz_ocr.schema import MAX_PRICE_SGD, MIN_PRICE_SGD, PriceRow

MODEL_LINE = re.compile(r"M/B((?:\s+(?:[UR]\d )?\d{3,5}[A-Z0-9]*(?: PLUS)?)+)")
MODEL = re.compile(r"(?:[UR]\d )?\d{3,5}[A-Z0-9]*(?: PLUS)?")
CORE_LINE = re.compile(r"Price((?:\s+\d{1,2}C/\d{1,2}T)+)")
CORE = re.compile(r"\d{1,2}C/\d{1,2}T")
INLINE_ALTERNATIVE = re.compile(r"\s*\(\s*([A-Za-z][A-Za-z ]*?)\s*[=\-–]?\s*\$\s?(\d{2,5})\s*\)")


@dataclass
class InfinityBundle(BundleTable):
    models: list[str] = field(default_factory=list)
    cores: int = 0

    @property
    def cpus(self) -> list[str] | None:
        if not self.models or self.cores != len(self.models):
            return None
        return list(self.models)


def read_bundle_headers(state: BundleState, line: str) -> str:
    for match in MODEL_LINE.finditer(line):
        title = header_title(line, match)
        if title is not None:
            models = MODEL.findall(match.group(1))
            state.replace_bundle(
                InfinityBundle(match.start(), title.start, title.text, models=models)
            )
        line = blank_header(line, match)
    for match in CORE_LINE.finditer(line):
        table = state.bundle_near(match.start())
        if table is not None:
            table.cores = len(CORE.findall(match.group(1)))
        line = blank_header(line, match)
    return line


def split_inline_alternative(row: PriceRow) -> list[PriceRow]:
    matches = list(INLINE_ALTERNATIVE.finditer(row.product))
    if len(matches) != 1 or row.variant is not None:
        return [row]
    match = matches[0]
    product = row.product[: match.start()] + row.product[match.end() :]
    base = row.model_copy(update={"product": " ".join(product.split())})
    alternative = base.model_copy(
        update={"variant": match.group(1), "price_sgd": int(match.group(2))}
    )
    if not MIN_PRICE_SGD <= alternative.price_sgd <= MAX_PRICE_SGD:
        return [base]
    return [base, alternative]


def parse_rows(layout_text: str) -> list[PriceRow]:
    rows = parse_bundle_page(layout_text, read_bundle_headers)
    return [split for row in rows for split in split_inline_alternative(row)]
