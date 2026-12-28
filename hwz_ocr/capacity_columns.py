import re
from dataclasses import dataclass

CAPACITY_PRICE = re.compile(r"(?<![\w.])(\d+ ?[GT]B) +\$ ?(\d+(?:\.\d{1,2})?)")
CELL = re.compile(r"\S+(?: \S+)*")
HEADER_LINES = 16
COLUMN_SLACK = 4


@dataclass(frozen=True)
class Entry:
    start: int
    end: int
    capacity: str
    price: float

    def holds(self, cell: re.Match) -> bool:
        center = (cell.start() + cell.end()) / 2
        return self.start - COLUMN_SLACK <= center <= self.end + COLUMN_SLACK

    def shares_column(self, other: "Entry") -> bool:
        return other.start < self.end and other.end > self.start


def entries_on(line: str) -> list[Entry]:
    return [
        Entry(match.start(), match.end(), match.group(1), float(match.group(2)))
        for match in CAPACITY_PRICE.finditer(line)
    ]


def header_above(lines: list[str], entries: list[list[Entry]], index: int, entry: Entry) -> str:
    header: list[str] = []
    for above in range(index - 1, max(index - HEADER_LINES, 0) - 1, -1):
        if any(entry.shares_column(other) for other in entries[above]):
            if header:
                break
            continue
        cells = [cell.group() for cell in CELL.finditer(lines[above]) if entry.holds(cell)]
        if header and not cells:
            break
        header = cells + header
    return " ".join(header)


def capacity_entries(lines: list[str]) -> list[tuple[str, str, float]]:
    """Each "capacity $price" cell with the heading of the column it sits in."""
    entries = [entries_on(line) for line in lines]
    return [
        (header_above(lines, entries, index, entry), entry.capacity, entry.price)
        for index, on_line in enumerate(entries)
        for entry in on_line
    ]
