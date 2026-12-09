import re
from dataclasses import dataclass, field

MAX_DATA_LINES_PER_CHUNK = 15
CPU_PRICE_TOKEN = re.compile(r"\$[\d,]+")
MIN_CPU_PRICE_TOKENS = 3
CPU_MODEL_TOKEN = re.compile(r"\b\d{3,5}[A-Za-z][A-Za-z0-9]*\b")
MIN_CPU_MODEL_TOKENS = 4
MAX_LINES_AFTER_HEADER = 2


def is_cpu_price_line(line: str) -> bool:
    stripped = line.strip()
    return (
        stripped.startswith("$") and len(CPU_PRICE_TOKEN.findall(stripped)) >= MIN_CPU_PRICE_TOKENS
    )


def is_cpu_header_line(line: str) -> bool:
    return len(CPU_MODEL_TOKEN.findall(line)) >= MIN_CPU_MODEL_TOKENS


def header_block(lines: list[str], header_index: int) -> list[int]:
    following: list[int] = []
    index = header_index + 1
    while index < len(lines) and len(following) < MAX_LINES_AFTER_HEADER:
        if lines[index].strip():
            following.append(index)
            if is_cpu_price_line(lines[index]):
                return [header_index, *following]
        index += 1
    return [header_index]


def header_blocks(lines: list[str]) -> dict[int, list[int]]:
    return {
        index: header_block(lines, index)
        for index, line in enumerate(lines)
        if is_cpu_header_line(line)
    }


@dataclass
class ChunkBuilder:
    title: str
    max_data_lines: int
    chunks: list[str] = field(default_factory=list)
    header: list[str] = field(default_factory=list)
    data: list[str] = field(default_factory=list)

    def flush(self) -> None:
        if any(line.strip() for line in self.data):
            self.chunks.append("\n".join([self.title, *self.header, *self.data]))
        self.data = []

    def start_section(self, header: list[str]) -> None:
        self.flush()
        self.header = header

    def add(self, line: str) -> None:
        if not line.strip():
            return
        self.data.append(line)
        if len(self.data) >= self.max_data_lines:
            self.flush()


def chunk_matrix_layout(
    layout_text: str, max_data_lines: int = MAX_DATA_LINES_PER_CHUNK
) -> list[str]:
    lines = layout_text.splitlines()
    blocks = header_blocks(lines)
    if not blocks:
        return [layout_text]
    first_header = min(blocks)
    builder = ChunkBuilder(
        title="\n".join(line for line in lines[:first_header] if line.strip()),
        max_data_lines=max_data_lines,
    )
    index = first_header
    while index < len(lines):
        if index in blocks:
            block = blocks[index]
            builder.start_section([lines[block_index] for block_index in block])
            index = block[-1] + 1
            continue
        builder.add(lines[index])
        index += 1
    builder.flush()
    return builder.chunks if len(builder.chunks) > 1 else [layout_text]


DENSE_CHUNK_MAX_TOKENS = 150
DENSE_MIN_PAGE_TOKENS = 300
DENSE_DATA_LINE_MIN_TOKENS = 3


def chunk_dense_layout(
    layout_text: str,
    count_tokens,
    max_tokens: int = DENSE_CHUNK_MAX_TOKENS,
    min_page_tokens: int = DENSE_MIN_PAGE_TOKENS,
) -> list[str]:
    """Split a price-dense page into chunks the model can answer in one response.

    Leading lines before the first data line (title and column headers) are
    repeated in every chunk; data lines are grouped by price-token budget.
    """
    if count_tokens(layout_text) < min_page_tokens:
        return [layout_text]
    lines = [line for line in layout_text.splitlines() if line.strip()]
    first_data = next(
        (
            index
            for index, line in enumerate(lines)
            if count_tokens(line) >= DENSE_DATA_LINE_MIN_TOKENS
        ),
        None,
    )
    if first_data is None:
        return [layout_text]
    header, data = lines[:first_data], lines[first_data:]
    chunks: list[list[str]] = [[]]
    budget = 0
    for line in data:
        tokens = count_tokens(line)
        if chunks[-1] and budget + tokens > max_tokens:
            chunks.append([])
            budget = 0
        chunks[-1].append(line)
        budget += tokens
    if len(chunks) == 1:
        return [layout_text]
    return ["\n".join([*header, *chunk]) for chunk in chunks]
