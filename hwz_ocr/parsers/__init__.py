from hwz_ocr.extract_text import parse_rows as parse_generic_rows
from hwz_ocr.parsers import fuwell, infinity, laser
from hwz_ocr.schema import PriceRow

VENDOR_PARSERS = {
    "fuwell": fuwell.parse_rows,
    "infinity": infinity.parse_rows,
    "laser": laser.parse_rows,
}


def parse_rows(layout_text: str, vendor: str) -> list[PriceRow]:
    vendor_parser = VENDOR_PARSERS.get(vendor)
    if vendor_parser is None:
        return parse_generic_rows(layout_text, vendor)
    return vendor_parser(layout_text)
