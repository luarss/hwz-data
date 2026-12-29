import re
from collections import Counter
from dataclasses import dataclass

from hwz_ocr.schema import MAX_PRICE_SGD, MIN_PRICE_SGD, PriceRow

BOARD_PRICE = re.compile(r"^\(\$(\d{2,5}(?:\.\d)?)\)$")
CELL = re.compile(r"^\$?(\d{2,5})\*?$")
DASH = "-"
CAPACITY = re.compile(r"^(?:\d+(?:\.\d+)?(?:GB|TB|T|G)|128|256|512)\*?$", re.IGNORECASE)
MIN_GRID_CELLS = 4
MIN_CAPACITY_COLUMNS = 3
LABEL_BAND = 14.0
COLUMN_REACH = 0.45
TITLE_MARGIN = 3.0
MAX_LABEL_GAP = 30.0
BLOCK_GAP = 30.0
ALIGNMENT = 5.0
MAX_CELL_GAP = 30.0
BOARD_CATEGORY = "Motherboard"
PROCESSOR_CATEGORY = "Processor"
BUNDLE_CATEGORY = "Motherboard + CPU Bundle"


def price(text: str) -> int | None:
    match = CELL.match(text)
    if match and MIN_PRICE_SGD <= int(match.group(1)) <= MAX_PRICE_SGD:
        return int(match.group(1))
    return None


@dataclass
class GridRow:
    top: float
    name: list
    board_price: int
    cells: list


def cell_run(words: list) -> list:
    run = []
    for word in words:
        if price(word.text) is None and word.text != DASH:
            break
        if run and word.center - run[-1].center > MAX_CELL_GAP:
            break
        run.append(word)
    return run


def grid_rows(lines: list) -> list[GridRow]:
    rows = []
    for line in lines:
        start = 0
        for index, word in enumerate(line.words):
            match = BOARD_PRICE.match(word.text)
            if not match:
                continue
            cells = cell_run(line.words[index + 1 :])
            if len(cells) >= MIN_GRID_CELLS:
                name = line.words[start : index + 1]
                rows.append(GridRow(line.top, name, float(match.group(1)), cells))
                start = index + 1 + len(cells)
    return rows


def nearest(word, centers: list[float]) -> int | None:
    index = min(range(len(centers)), key=lambda i: abs(centers[i] - word.center))
    pitch = min(b - a for a, b in zip(centers, centers[1:]))
    return index if abs(centers[index] - word.center) <= pitch * COLUMN_REACH else None


def column_labels(lines: list, top: float, centers: list[float]) -> list[str]:
    labels = [[] for _ in centers]
    for line in lines:
        if not top - LABEL_BAND < line.top < top - 1:
            continue
        for word in line.words:
            if not word.is_header or word.text.startswith("$"):
                continue
            index = nearest(word, centers)
            if index is not None:
                labels[index].append(word.text)
    return [" ".join(label) for label in labels]


Columns = tuple[list[float], list[str]]


def new_heading(lines: list, top: float, bottom: float, centers: list[float]) -> bool:
    return any(
        word.is_header and centers[0] <= word.center <= centers[-1]
        for line in lines
        if top < line.top < bottom
        for word in line.words
    )


def grid_blocks(lines: list, found: list[GridRow]) -> list[list[GridRow]]:
    blocks: list[list[GridRow]] = []
    for row in found:
        previous = blocks[-1][-1] if blocks else None
        if (
            previous
            and row.top - previous.top <= BLOCK_GAP
            and abs(row.cells[0].center - previous.cells[0].center) <= ALIGNMENT
            and not new_heading(
                lines, previous.top, row.top, [cell.center for cell in previous.cells]
            )
        ):
            blocks[-1].append(row)
        else:
            blocks.append([row])
    return blocks


def aligned(cells: list, centers: list[float]) -> bool:
    return len(cells) >= len(centers) and all(
        abs(cell.center - center) <= ALIGNMENT for cell, center in zip(cells, centers)
    )


def cpu_rows(
    lines: list, top: float, centers: list[float], labels: list[str]
) -> tuple[list[PriceRow], set[int]]:
    rows, consumed = [], set()
    for line in lines:
        if not top - LABEL_BAND < line.top < top - 1:
            continue
        for word in line.words:
            index = nearest(word, centers)
            if index is None or not word.text.startswith("$"):
                continue
            value = price(word.text.replace(",", ""))
            if value is not None:
                rows.append(
                    PriceRow(category=PROCESSOR_CATEGORY, product=labels[index], price_sgd=value)
                )
                consumed.add(id(word))
    return rows, consumed


def block_columns(
    lines: list, block: list[GridRow], previous: Columns | None, previous_bottom: float
) -> Columns | None:
    width = Counter(len(row.cells) for row in block).most_common(1)[0][0]
    complete = [row for row in block if len(row.cells) == width]
    centers = [word.center for word in complete[0].cells]
    labels = column_labels(lines, block[0].top, centers)
    labelled = next((i for i, label in enumerate(labels) if not label), len(labels))
    if labelled >= MIN_GRID_CELLS:
        return centers[:labelled], labels[:labelled]
    if (
        previous
        and aligned(complete[0].cells, previous[0])
        and not new_heading(lines, previous_bottom, block[0].top, previous[0])
    ):
        return previous
    return None


def block_rows(
    lines: list, block: list[GridRow], centers: list[float], labels: list[str]
) -> tuple[list[PriceRow], set[int]]:
    width = len(centers)
    rows, consumed = cpu_rows(lines, block[0].top, centers, labels)
    for row in block:
        name = " ".join(word.text for word in row.name[:-1])
        if not name or not aligned(row.cells, centers):
            continue
        brand = name.split()[0]
        rows.append(
            PriceRow(category=BOARD_CATEGORY, brand=brand, product=name, price_sgd=row.board_price)
        )
        for label, word in zip(labels, row.cells):
            if price(word.text) is None:
                continue
            rows.append(
                PriceRow(
                    category=BUNDLE_CATEGORY,
                    brand=brand,
                    product=name,
                    bundle_cpu=label,
                    price_sgd=price(word.text),
                )
            )
        consumed |= {id(word) for word in [*row.name, *row.cells[:width]]}
    return rows, consumed


def heading_words(lines: list, top: float, centers: list[float]) -> set[int]:
    return {
        id(word)
        for line in lines
        if top - LABEL_BAND < line.top < top - 1
        for word in line.words
        if word.is_header and nearest(word, centers) is not None
    }


def parse_grid(lines: list) -> tuple[list[PriceRow], set[int]]:
    rows, consumed = [], set()
    previous: Columns | None = None
    previous_bottom = 0.0
    for block in grid_blocks(lines, grid_rows(lines)):
        columns = block_columns(lines, block, previous, previous_bottom)
        if columns is None:
            continue
        previous, previous_bottom = columns, block[-1].top
        found, used = block_rows(lines, block, *columns)
        rows.extend(found)
        consumed |= used | heading_words(lines, block[0].top, columns[0])
    return rows, consumed


@dataclass
class CapacityTable:
    top: float
    left: float
    title: str
    columns: list
    heading: list

    @property
    def centers(self) -> list[float]:
        return [word.center for word in self.columns]

    @property
    def right(self) -> float:
        return self.columns[-1].x1 + TITLE_MARGIN


def label_runs(words: list) -> list[tuple[int, int]]:
    runs, start = [], None
    for index, word in enumerate([*words, None]):
        adjacent = (
            start is not None
            and word is not None
            and word.x0 - words[index - 1].x1 <= MAX_LABEL_GAP
        )
        if word is not None and CAPACITY.match(word.text) and (start is None or adjacent):
            start = index if start is None else start
            continue
        if start is not None and index - start >= MIN_CAPACITY_COLUMNS:
            runs.append((start, index))
        start = index if word is not None and CAPACITY.match(word.text) else None
    return runs


def adjacent_words(words: list, following) -> list:
    title = []
    for word in reversed(words):
        if following.x0 - word.x1 > MAX_LABEL_GAP:
            break
        title.insert(0, word)
        following = word
    return title


def capacity_tables(lines: list) -> list[CapacityTable]:
    tables = []
    for line in lines:
        headers = [word for word in line.words if word.is_header]
        previous_end = 0
        for start, end in label_runs(headers):
            title = adjacent_words(headers[previous_end:start], headers[start])
            previous_end = end
            if title:
                text = " ".join(word.text for word in title)
                columns = headers[start:end]
                left = title[0].x0 - TITLE_MARGIN
                tables.append(CapacityTable(line.top, left, text, columns, [*title, *columns]))
    return tables


def overlaps(first: CapacityTable, left: float, right: float) -> bool:
    return first.left < right and left < first.right


def table_end(table: CapacityTable, lines: list) -> float:
    for line in lines:
        if line.top > table.top and any(
            word.is_header and table.left <= word.center <= table.right for word in line.words
        ):
            return line.top
    return float("inf")


def is_unlabelled_cell(word, centers: list[float]) -> bool:
    pitch = min(b - a for a, b in zip(centers, centers[1:]))
    return price(word.text) is not None and 0 < centers[0] - word.center <= pitch * 1.5


def table_rows(table: CapacityTable, lines: list, consumed: set[int]):
    rows, used = [], set()
    end = table_end(table, lines)
    for line in lines:
        if not table.top < line.top < end:
            continue
        words = [
            word
            for word in line.words
            if table.left <= word.center <= table.right and id(word) not in consumed
        ]
        cells, name = {}, []
        for word in words:
            index = nearest(word, table.centers)
            if index is None:
                name.append(word)
            elif price(word.text) is not None or word.text == DASH:
                cells[index] = word
        priced = {i: price(w.text) for i, w in cells.items() if price(w.text) is not None}
        while name and is_unlabelled_cell(name[-1], table.centers):
            name.pop()
        if not priced or not any(c.isalpha() for w in name for c in w.text):
            continue
        product = " ".join(word.text for word in name)
        for index, value in sorted(priced.items()):
            rows.append(
                PriceRow(
                    category=table.title,
                    brand=product.split()[0],
                    product=product,
                    variant=table.columns[index].text,
                    price_sgd=value,
                )
            )
        used |= {id(word) for word in [*name, *cells.values()]}
    return rows, used


def parse_tables(lines: list) -> tuple[list[PriceRow], set[int]]:
    rows, consumed = parse_grid(lines)
    for table in capacity_tables(lines):
        found, used = table_rows(table, lines, consumed)
        rows.extend(found)
        consumed |= used
        if found:
            consumed |= {id(word) for word in table.heading}
    return rows, consumed
