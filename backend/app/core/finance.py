"""Farm finance rules (Phase 17).

A **finance entry** is one income or expense line for one farm: a date, a category, an
amount in INR and an optional note. The farmer's books, in other words.

Money
-----
Amounts are ``Decimal`` quantised to paise (:data:`MONEY_QUANT`), stored in PostgreSQL
``NUMERIC(14, 2)`` — never a float, so totals add up exactly. An amount must be strictly
positive: a zero or negative entry is a typo, and the **direction** is carried by
:class:`EntryKind`, not by a sign. That keeps one convention instead of two, and makes
"total income" and "total expense" plain sums.

Categories
----------
Income and expense categories are separate vocabularies, because "seeds" is never income.
The list is a plain constant for now, like the crop catalogue.
"""

from decimal import Decimal, InvalidOperation
from enum import StrEnum

# Money is INR with two decimal places everywhere in the project.
MONEY_QUANT = Decimal("0.01")
# NUMERIC(14, 2) ceiling — far beyond any single farm entry.
MAX_AMOUNT = Decimal("999999999999.99")

NOTE_MAX_LENGTH = 500


class EntryKind(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"


ENTRY_KINDS: tuple[str, ...] = tuple(k.value for k in EntryKind)


class IncomeCategory(StrEnum):
    CROP_SALE = "crop_sale"
    SUBSIDY = "subsidy"
    RENTAL_INCOME = "rental_income"
    OTHER = "other"


class ExpenseCategory(StrEnum):
    SEEDS = "seeds"
    FERTILISER = "fertiliser"
    LABOUR = "labour"
    EQUIPMENT = "equipment"
    TRANSPORT = "transport"
    IRRIGATION = "irrigation"
    PESTICIDE = "pesticide"
    OTHER = "other"


INCOME_CATEGORIES: tuple[str, ...] = tuple(c.value for c in IncomeCategory)
EXPENSE_CATEGORIES: tuple[str, ...] = tuple(c.value for c in ExpenseCategory)

CATEGORIES_BY_KIND: dict[str, tuple[str, ...]] = {
    EntryKind.INCOME.value: INCOME_CATEGORIES,
    EntryKind.EXPENSE.value: EXPENSE_CATEGORIES,
}

# Human labels, kept beside the vocabulary so the API, UI and tests agree.
CATEGORY_LABELS: dict[str, str] = {
    "crop_sale": "Crop sale",
    "subsidy": "Subsidy",
    "rental_income": "Rental income",
    "seeds": "Seeds",
    "fertiliser": "Fertiliser",
    "labour": "Labour",
    "equipment": "Equipment",
    "transport": "Transport",
    "irrigation": "Irrigation",
    "pesticide": "Pesticide",
    "other": "Other",
}


def normalise_amount(value: object) -> Decimal:
    """Parse a strictly positive INR amount with at most 2 decimals.

    Raises ``ValueError`` for anything that is not a real amount of money.
    """
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("amount must be a number") from exc
    if not amount.is_finite():
        raise ValueError("amount must be a number")
    if amount <= 0:
        raise ValueError("amount must be greater than zero")
    if amount > MAX_AMOUNT:
        raise ValueError(f"amount exceeds the maximum of {MAX_AMOUNT}")
    if amount.as_tuple().exponent < -2:  # type: ignore[operator]
        raise ValueError("amount supports at most 2 decimal places (paise)")
    return amount.quantize(MONEY_QUANT)


def validate_category(kind: str, category: str) -> str:
    """Return the category if it belongs to ``kind``'s vocabulary, else raise."""
    allowed = CATEGORIES_BY_KIND.get(kind, ())
    if category not in allowed:
        raise ValueError(
            f"unknown {kind} category {category!r}; use one of: {', '.join(allowed)}"
        )
    return category


def net_cash_flow(*, income: Decimal, expense: Decimal) -> Decimal:
    """Income minus expense, quantised to paise."""
    return (income - expense).quantize(MONEY_QUANT)
