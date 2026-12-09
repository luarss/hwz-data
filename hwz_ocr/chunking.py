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
