import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from openai import OpenAIError

from hwz_ocr.llm.router import RouterExhausted
from hwz_ocr.schema import SCANNED_VENDORS, PageResult, PageStatus, PriceRow

logger = logging.getLogger(__name__)

MAX_ROWS_PER_REQUEST = 80
PRICE_TOLERANCE = 0.005
MISMATCHED_ROW_RATIO_LIMIT = 0.05
VERIFIER_PREFERENCE = ["gemini", "zai", "groq"]

VERIFY_PROMPT = """You are checking one page of a Singapore computer-shop price list image.

Below is a numbered list of products said to be on this page. For each one, find it on the
image and read the selling price printed for that exact product (and variant, if given).

Return STRICT JSON only, exactly this shape:
{"prices": [{"i": number, "price_sgd": number|null}]}

Rules:
- One entry per numbered product, using its number as "i".
- price_sgd is the selling price as printed, in SGD, no currency symbol or separators.
- If a product has a struck-out SRP and a selling price, give the selling price.
- Use null when the product is not on the image or its price is unreadable. Never guess.

Products:
"""

ProductKey = tuple[str, str | None, str | None]
PriceReader = Callable[[bytes, list[ProductKey]], dict[ProductKey, float | None]]


def product_key(row: PriceRow) -> ProductKey:
    return (row.product, row.variant, row.bundle_cpu)


def describe_key(index: int, key: ProductKey) -> str:
    product, variant, bundle_cpu = key
    parts = [product]
    if variant:
        parts.append(f"variant: {variant}")
    if bundle_cpu:
        parts.append(f"bundled CPU: {bundle_cpu}")
    return f"{index}. " + " | ".join(parts)


def build_prompt(keys: list[ProductKey]) -> str:
    return VERIFY_PROMPT + "\n".join(
        describe_key(index, key) for index, key in enumerate(keys, start=1)
    )


def first_json_object(text: str) -> dict:
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in verifier response")
    payload, _ = json.JSONDecoder().raw_decode(text[start:])
    if not isinstance(payload, dict):
        raise ValueError("verifier response is not a JSON object")
    return payload


def parse_prices(response_text: str, keys: list[ProductKey]) -> dict[ProductKey, float | None]:
    payload = first_json_object(response_text)
    read: dict[ProductKey, float | None] = {key: None for key in keys}
    for entry in payload.get("prices", []):
        index = entry.get("i")
        price = entry.get("price_sgd")
        if isinstance(index, int) and 1 <= index <= len(keys):
            read[keys[index - 1]] = float(price) if isinstance(price, (int, float)) else None
    return read


def batches(keys: list[ProductKey]) -> list[list[ProductKey]]:
    return [
        keys[start : start + MAX_ROWS_PER_REQUEST]
        for start in range(0, len(keys), MAX_ROWS_PER_REQUEST)
    ]


def router_reader(router) -> PriceReader:
    def read_prices(image_png: bytes, keys: list[ProductKey]) -> dict[ProductKey, float | None]:
        read: dict[ProductKey, float | None] = {}
        for batch in batches(keys):
            response_text, _, _ = router.complete(
                prompt=build_prompt(batch),
                image_png=image_png,
                needs_vision=True,
                preferred=VERIFIER_PREFERENCE,
            )
            read.update(parse_prices(response_text, batch))
        return read

    return read_prices


@dataclass
class CachingReader:
    reader: PriceReader
    cache: dict[ProductKey, float | None] = field(default_factory=dict)

    def __call__(self, image_png: bytes, keys: list[ProductKey]) -> dict[ProductKey, float | None]:
        missing = list(dict.fromkeys(key for key in keys if key not in self.cache))
        if missing:
            self.cache.update(self.reader(image_png, missing))
        return {key: self.cache[key] for key in keys}


def price_matches(row: PriceRow, read_price: float | None) -> bool:
    return read_price is not None and abs(read_price - row.price_sgd) <= PRICE_TOLERANCE


@dataclass(frozen=True)
class Verification:
    kept: list[PriceRow]
    mismatched: list[PriceRow]

    @property
    def mismatch_ratio(self) -> float:
        total = len(self.kept) + len(self.mismatched)
        return len(self.mismatched) / total if total else 0.0


def verify_rows(rows: list[PriceRow], image_png: bytes, reader: PriceReader) -> Verification:
    read = reader(image_png, list(dict.fromkeys(product_key(row) for row in rows)))
    kept = [row for row in rows if price_matches(row, read[product_key(row)])]
    mismatched = [row for row in rows if not price_matches(row, read[product_key(row)])]
    return Verification(kept=kept, mismatched=mismatched)


def needs_verification(result: PageResult, image_png: bytes | None) -> bool:
    return bool(result.rows) and image_png is not None and result.vendor in SCANNED_VENDORS


def describe_mismatch(rows: list[PriceRow]) -> str:
    return ", ".join(f"{row.product} = {row.price_sgd:g}" for row in rows[:3])


def apply_verification(
    result: PageResult, image_png: bytes | None, reader: PriceReader
) -> PageResult:
    if image_png is None or not needs_verification(result, image_png):
        return result
    try:
        verification = verify_rows(result.rows, image_png, reader)
    except (RouterExhausted, OpenAIError, ValueError) as error:
        logger.warning(
            "%s page %d: verifier unavailable: %s", result.sha256, result.page_number, error
        )
        return result
    if verification.mismatch_ratio > MISMATCHED_ROW_RATIO_LIMIT:
        detail = (
            f"{len(verification.mismatched)}/{len(result.rows)} prices not confirmed on image: "
            f"{describe_mismatch(verification.mismatched)}"
        )
        return result.model_copy(
            update={
                "status": PageStatus.QUARANTINED,
                "quarantine_reason": f"rows_verified: {detail}",
            }
        )
    return result.model_copy(update={"rows": verification.kept})
