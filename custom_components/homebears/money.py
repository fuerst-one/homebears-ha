"""Amounts between Homebears' integer minor units and the decimal amounts people type and read."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

# As in Homebears (App\Money\Currency): among the currencies it supports, these have no minor unit.
WITHOUT_MINOR_UNITS = frozenset({"ISK", "JPY", "KRW"})


def minor_digits(currency: str) -> int:
    return 0 if currency.upper() in WITHOUT_MINOR_UNITS else 2


def to_minor(amount: float, currency: str) -> int:
    # Through str, so 24.9 is 2490 and not 2489 from its binary approximation.
    scaled = Decimal(str(amount)).scaleb(minor_digits(currency))
    return int(scaled.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def from_minor(amount_minor: int, currency: str) -> Decimal:
    return Decimal(amount_minor).scaleb(-minor_digits(currency))
