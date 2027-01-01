from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

# Approximate FX rates anchored to 1 unit -> INR for offline-safe multi-currency rollups.
RATES_TO_INR: dict[str, Decimal] = {
    "INR": Decimal("1"),
    "USD": Decimal("84.0"),
    "EUR": Decimal("91.0"),
    "GBP": Decimal("106.5"),
    "AED": Decimal("22.87"),
    "SGD": Decimal("62.5"),
    "CAD": Decimal("61.0"),
    "AUD": Decimal("55.2"),
    "JPY": Decimal("0.56"),
    "THB": Decimal("2.42"),
}


def convert_amount(
    amount: Decimal,
    from_currency: str,
    to_currency: str,
) -> Decimal:
    """Convert amount from from_currency into to_currency using safe FX rates."""
    src = (from_currency or "INR").upper().strip()
    dst = (to_currency or "INR").upper().strip()
    if src == dst:
        return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    src_rate = RATES_TO_INR.get(src)
    dst_rate = RATES_TO_INR.get(dst)
    if src_rate is None or dst_rate is None or dst_rate == 0:
        return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    in_inr = amount * src_rate
    converted = in_inr / dst_rate
    return converted.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def has_fx_rate(currency: str) -> bool:
    return (currency or "").upper().strip() in RATES_TO_INR
