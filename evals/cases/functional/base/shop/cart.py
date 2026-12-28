from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def line_total(price, quantity):
    """Price of one cart line, rounded to cents."""
    return (Decimal(price) * quantity).quantize(CENT, rounding=ROUND_HALF_UP)


def total(items):
    """Sum of all cart lines. `items` is a list of (price, quantity)."""
    return sum((line_total(p, q) for p, q in items), Decimal("0"))
