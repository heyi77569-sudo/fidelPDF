"""Option B pricing catalog, smart SKU deficit recommender, and page credit calculator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal, Optional


@dataclass(frozen=True)
class CreditPackSku:
    sku: str
    label: str
    amount_cents: int
    currency: str
    credits: int
    recommended: bool = False
    savings_badge: str = ""


CREDIT_PACK_SKUS: tuple[CreditPackSku, ...] = (
    CreditPackSku(
        sku="pack_starter_15",
        label="Starter",
        amount_cents=499,
        currency="USD",
        credits=15,
        recommended=False,
        savings_badge="",
    ),
    CreditPackSku(
        sku="pack_pro_80",
        label="Pro Pack",
        amount_cents=1499,
        currency="USD",
        credits=80,
        recommended=True,
        savings_badge="Save 43%",
    ),
    CreditPackSku(
        sku="pack_studio_350",
        label="Studio Pack",
        amount_cents=4900,
        currency="USD",
        credits=350,
        recommended=False,
        savings_badge="Save 58%",
    ),
)

SKU_BY_ID: dict[str, CreditPackSku] = {pack.sku: pack for pack in CREDIT_PACK_SKUS}

RouteChannel = Literal["native_vector", "ocr_inpainted", "bypass_clean", "bypass_visual"]


def get_sku(sku: str) -> CreditPackSku:
    pack = SKU_BY_ID.get(sku)
    if pack is None:
        raise ValueError(f"Unknown credit pack SKU: {sku!r}")
    return pack


def recommend_sku_for_deficit(required_credits: int, current_balance: int) -> CreditPackSku:
    """Smart SKU highlight per 01_PRODUCT_DESIGN.md §5:
    deficit <= 15 -> $4.99 (15pt); 16..80 -> $14.99 (80pt); > 80 -> $49 (350pt).
    """
    deficit = max(0, int(required_credits) - max(0, int(current_balance)))
    if deficit <= 15:
        return SKU_BY_ID["pack_starter_15"]
    if deficit <= 80:
        return SKU_BY_ID["pack_pro_80"]
    return SKU_BY_ID["pack_studio_350"]


def compute_page_credit_cost(
    route_channel: str,
    *,
    has_translatable_blocks: bool = True,
    translate_images: bool = False,
) -> int:
    """Transparent per-page credit rule:
    - Blank / zero translatable blocks -> 0 credits
    - Scan OCR (`ocr_inpainted`), `bypass_visual`, or `translate_images=True` -> 2 credits
    - Standard vector (`native_vector` / `bypass_clean`) -> 1 credit
    """
    if not has_translatable_blocks:
        return 0
    if route_channel in ("ocr_inpainted", "bypass_visual") or translate_images:
        return 2
    return 1


def summarize_page_costs(costs: Iterable[int]) -> dict[str, int]:
    total = 0
    blank_pages = 0
    vector_pages = 0
    vision_pages = 0
    for c in costs:
        if c == 0:
            blank_pages += 1
        elif c == 1:
            vector_pages += 1
            total += 1
        elif c == 2:
            vision_pages += 1
            total += 2
        else:
            raise ValueError(f"Invalid per-page credit cost: {c}")
    return {
        "total_credits": total,
        "blank_pages": blank_pages,
        "vector_pages": vector_pages,
        "vision_pages": vision_pages,
    }
