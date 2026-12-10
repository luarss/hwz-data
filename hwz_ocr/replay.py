"""Replay stored model responses through the response parser, offline.

`data/intermediate/<vendor>/<sha>/p<N>.llm.json` keeps the raw model answer for
every extracted page (chunked pages hold one JSON value per chunk, newline
separated). Re-parsing them with the current parser shows what a parsing change
does to real data, in seconds and without any provider call.
"""

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from hwz_ocr.structure import ResponseFormatError, parse_response

DECODER = json.JSONDecoder()


def split_responses(text: str) -> list[str]:
    """Split a stored answer into the per-chunk responses it was joined from."""
    pieces: list[str] = []
    position = 0
    while True:
        starts = [
            index for index in (text.find("{", position), text.find("[", position)) if index >= 0
        ]
        if not starts:
            return pieces
        start = min(starts)
        try:
            _, end = DECODER.raw_decode(text, start)
        except json.JSONDecodeError:
            pieces.append(text[start:])
            return pieces
        pieces.append(text[start:end])
        position = end


@dataclass
class VendorReplay:
    pages: int = 0
    chunks: int = 0
    failed_chunks: int = 0
    pages_with_failed_chunk: int = 0
    rows: int = 0
    invalid_rows: int = 0
    reasons: Counter = field(default_factory=Counter)


def replay(data_dir: Path, vendor: str | None = None) -> dict[str, VendorReplay]:
    results: dict[str, VendorReplay] = defaultdict(VendorReplay)
    for path in sorted((data_dir / "intermediate").glob("*/*/p*.llm.json")):
        page_vendor = path.parent.parent.name
        if vendor and page_vendor != vendor:
            continue
        summary = results[page_vendor]
        summary.pages += 1
        failed = False
        for response in split_responses(path.read_text()) or [""]:
            summary.chunks += 1
            try:
                parsed = parse_response(response, 1)
            except ResponseFormatError as error:
                summary.failed_chunks += 1
                summary.reasons[str(error).split(":")[0]] += 1
                failed = True
                continue
            summary.rows += len(parsed.rows)
            summary.invalid_rows += parsed.invalid_count
        summary.pages_with_failed_chunk += failed
    return results


def format_replay(results: dict[str, VendorReplay]) -> str:
    lines = [
        "| vendor | pages | chunks | failed chunks | pages hit | rows | invalid rows | failure reasons |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, summary in sorted(results.items()):
        reasons = ", ".join(f"{reason} {count}" for reason, count in summary.reasons.most_common())
        lines.append(
            f"| {name} | {summary.pages} | {summary.chunks} | {summary.failed_chunks} "
            f"| {summary.pages_with_failed_chunk} | {summary.rows} | {summary.invalid_rows} | {reasons} |"
        )
    return "\n".join(lines)
