"""Money is always integer minor units (tetri). Never floats (CLAUDE.md Rule 5)."""
from decimal import Decimal, ROUND_HALF_UP


def to_minor(amount) -> int:
    """'47', 47, Decimal('47.5') -> 4700 / 4750. Floats are converted via str to avoid binary noise."""
    if isinstance(amount, float):
        amount = repr(amount)
    value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return int(value * 100)


def to_decimal(minor: int) -> Decimal:
    return (Decimal(minor) / 100).quantize(Decimal("0.01"))


def fmt(minor: int, currency: str = "GEL") -> str:
    symbol = {"GEL": "₾", "USD": "$", "EUR": "€"}.get(currency, " " + currency)
    text = f"{to_decimal(minor):.2f}"
    if text.endswith(".00"):
        text = text[:-3]
    return f"{text}{symbol}" if currency == "GEL" else f"{symbol}{text}"


def api_amount(minor: int) -> str:
    """Amount as a 2-decimal string for bank APIs."""
    return f"{to_decimal(minor):.2f}"


def price_cap_minor(budget_minor: int, margin_percent: int) -> int:
    return budget_minor * (100 + margin_percent) // 100
