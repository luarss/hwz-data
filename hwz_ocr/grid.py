"""Deterministic parser for CPU-by-motherboard price grids in text-layer PDFs.

A grid row is a name cell ending in a parenthesised board-alone price,
followed by one price per CPU column. Column headers sit above the first
grid row and are matched to price columns by x-centre alignment.
"""

import re
from collections import defaultdict

from hwz_ocr.schema import PriceRow

ROW_TOLERANCE = 2.0
MIN_GRID_COLUMNS = 4
HEADER_BAND = 14.0
BOARD_PRICE = re.compile(r"^\(\$?(\d{2,5})\)$")
PRICE_WORD = re.compile(r"^\$?(\d{2,5})$")
BUNDLE_CATEGORY = "Motherboard + CPU Bundle"
BOARD_CATEGORY = "Motherboard"


def _center(word: dict) -> float:
    return (word["x0"] + word["x1"]) / 2


def _lines(words: list[dict]) -> list[list[dict]]:
    grouped: dict[int, list[dict]] = defaultdict(list)
    for word in sorted(words, key=lambda w: w["top"]):
        for key in grouped:
            if abs(key - word["top"]) <= ROW_TOLERANCE:
                grouped[key].append(word)
                break
        else:
            grouped[word["top"]].append(word)
    return [sorted(line, key=lambda w: w["x0"]) for _, line in sorted(grouped.items())]


def _grid_row(line: list[dict]) -> tuple[str, int, list[dict]] | None:
    for index, word in enumerate(line):
        match = BOARD_PRICE.match(word["text"])
        if not match:
            continue
        prices = [w for w in line[index + 1 :] if PRICE_WORD.match(w["text"])]
        if len(prices) >= MIN_GRID_COLUMNS and len(prices) == len(line) - index - 1:
            name = " ".join(w["text"] for w in line[:index])
            return name, int(match.group(1)), prices
    return None


def _column_labels(words: list[dict], first_top: float, centers: list[float]) -> list[str]:
    pitch = min(b - a for a, b in zip(centers, centers[1:], strict=False))
    band = [
        w
        for w in words
        if first_top - HEADER_BAND < w["top"] < first_top - 1 and not w["text"].startswith("$")
    ]
    labels: dict[int, list[dict]] = defaultdict(list)
    for word in band:
        nearest = min(range(len(centers)), key=lambda i: abs(centers[i] - _center(word)))
        if abs(centers[nearest] - _center(word)) <= pitch * 0.75:
            labels[nearest].append(word)
    return [
        " ".join(
            w["text"].lstrip("$")
            for w in sorted(labels[i], key=lambda w: (round(w["top"]), w["x0"]))
        )
        for i in range(len(centers))
    ]


def parse_grid(words: list[dict], brand_of=None) -> list[PriceRow]:
    rows: list[PriceRow] = []
    grid = [(line, parsed) for line in _lines(words) if (parsed := _grid_row(line))]
    if not grid:
        return rows
    first_line, (_, _, first_prices) = grid[0]
    centers = [_center(w) for w in first_prices]
    labels = _column_labels(words, first_line[0]["top"], centers)
    for line, (name, board_price, prices) in grid:
        if len(prices) != len(centers):
            continue
        brand = name.split()[0] if name else None
        rows.append(
            PriceRow(category=BOARD_CATEGORY, brand=brand, product=name, price_sgd=board_price)
        )
        for label, word in zip(labels, prices, strict=True):
            if not label:
                continue
            rows.append(
                PriceRow(
                    category=BUNDLE_CATEGORY,
                    brand=brand,
                    product=name,
                    bundle_cpu=label,
                    price_sgd=int(PRICE_WORD.match(word["text"]).group(1)),
                )
            )
    return rows
