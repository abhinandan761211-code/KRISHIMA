"""Shop and product rules (Phase 24).

Small enough to live beside the service: which statuses exist, the one category supported for
this version, and the two input rules the API and the database both enforce — a positive price
and a non-negative **whole-unit** stock.
"""

from __future__ import annotations

import re
from decimal import Decimal
from enum import StrEnum
from typing import NamedTuple

from app.core.payments import money
from app.core.purchase import MAX_PRICE_PER_KG

SHOP_NAME_MAX = 120
PRODUCT_NAME_MAX = 160
UNIT_LABEL_MAX = 40
DESCRIPTION_MAX = 500

# A farm tool may cost more than a kg of produce; the ceiling is the shared money ceiling of
# the app so one number governs "a price we accept".
MAX_PRICE_PER_UNIT = MAX_PRICE_PER_KG
MAX_STOCK_UNITS = 1_000_000


class ProductStatus(StrEnum):
    """Visibility of a product.

    ``published`` is in the farmer-facing catalog (zero stock still lists, as *Out of stock*);
    ``paused`` is hidden from it but stays visible to the owner.
    """

    PUBLISHED = "published"
    PAUSED = "paused"


PRODUCT_STATUSES: tuple[str, ...] = tuple(s.value for s in ProductStatus)
PUBLIC_PRODUCT_STATUSES: frozenset[str] = frozenset({ProductStatus.PUBLISHED.value})


class ProductCategory(StrEnum):
    """What kind of farm-supply the product is.

    Farm supplies covers the four things a farmer buys before a season: **seeds**,
    **fertilizers**, **crop protection** (pesticides, fungicides) and **tools**. The original
    ``farm_tool`` value is kept so existing rows and clients keep working.
    """

    SEEDS = "seeds"
    FERTILIZER = "fertilizer"
    CROP_PROTECTION = "crop_protection"
    FARM_TOOL = "farm_tool"


PRODUCT_CATEGORIES: tuple[str, ...] = tuple(c.value for c in ProductCategory)


def product_status(status: str) -> ProductStatus:
    """Parse a status, rejecting anything unknown with a clear boundary for the caller."""
    try:
        return ProductStatus(status)
    except ValueError:  # pragma: no cover - guarded by the dependency's Literal
        raise ValueError(f"unknown product status {status!r}") from None


def is_out_of_stock(stock_units: int) -> bool:
    return stock_units <= 0


# ``low_stock_threshold`` is a whole count, bounded like stock itself.
MAX_LOW_STOCK_THRESHOLD = MAX_STOCK_UNITS


def is_low_stock(stock_units: int, low_stock_threshold: int | None) -> bool:
    """A published product is low when its available units are **at or below** the threshold.

    ``None`` means no threshold is configured, which is not low. ``0`` is a real threshold:
    it flags the product only once it has reached zero, and not sooner.
    """
    if low_stock_threshold is None:
        return False
    return stock_units <= low_stock_threshold


def normalise_price(value: Decimal) -> Decimal:
    """Money as the app stores it: two decimal places, rounded half-up."""
    return money(value)


# --- comparable unit price --------------------------------------------------
#
# Supplies are sold in different packs and labels ("5 kg", "1 L", "500 ml", "piece"). To
# let a shopper compare them, the catalog reports a **base-unit price** where the label can
# be normalised:
#
# * a weight → INR per kg;
# * a volume → INR per litre;
# * a bare count word (piece, set) → INR per piece.
#
# A label like "5 kg" means one selling unit *is* 5 kg, so the base price is
# ``price_per_unit / 5``. A label that carries no parseable size has no base price.

_BASE_UNIT_ALIASES: dict[str, tuple[str, Decimal]] = {
    "kg": ("kg", Decimal(1)),
    "kgs": ("kg", Decimal(1)),
    "kilogram": ("kg", Decimal(1)),
    "kilograms": ("kg", Decimal(1)),
    "g": ("kg", Decimal("0.001")),
    "gm": ("kg", Decimal("0.001")),
    "gram": ("kg", Decimal("0.001")),
    "grams": ("kg", Decimal("0.001")),
    "quintal": ("kg", Decimal(100)),
    "qtl": ("kg", Decimal(100)),
    "litre": ("l", Decimal(1)),
    "liter": ("l", Decimal(1)),
    "litres": ("l", Decimal(1)),
    "liters": ("l", Decimal(1)),
    "l": ("l", Decimal(1)),
    "ml": ("l", Decimal("0.001")),
    "piece": ("piece", Decimal(1)),
    "pieces": ("piece", Decimal(1)),
    "pc": ("piece", Decimal(1)),
    "pcs": ("piece", Decimal(1)),
    "set": ("piece", Decimal(1)),
    "unit": ("piece", Decimal(1)),
    "units": ("piece", Decimal(1)),
}

_LABEL_PATTERN = re.compile(r"^\s*(?P<size>\d+(?:\.\d+)?)?\s*(?P<unit>[A-Za-z]+)\s*$")


class UnitPrice(NamedTuple):
    base_unit: str
    amount: Decimal


def comparable_unit_price(price_per_unit: Decimal, unit_label: str) -> UnitPrice | None:
    """INR per base unit (kg / l / piece) for a price given per labelled pack, or ``None``.

    ``unit_label`` is the product's free-text pack ("5 kg", "1 L", "piece"). A leading
    number is the pack size **in that unit**; without one the pack is treated as a single
    base unit.
    """
    match = _LABEL_PATTERN.match(unit_label or "")
    if match is None:
        return None
    entry = _BASE_UNIT_ALIASES.get((match.group("unit") or "").lower())
    if entry is None:
        return None
    base_unit, factor = entry
    size = Decimal(match.group("size")) if match.group("size") else Decimal(1)
    amount = size * factor
    if amount <= 0:
        return None
    # 4 dp keeps a gram-level seed price meaningful (paise of a rupees-per-kg figure).
    return UnitPrice(
        base_unit=base_unit,
        amount=(price_per_unit / amount).quantize(Decimal("0.0001")),
    )
