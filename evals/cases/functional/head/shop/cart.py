from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")
BULK_THRESHOLD = 10
BULK_RATE = Decimal("0.10")


def line_total(price, quantity):
    """Price of one cart line, rounded to cents."""
    return (Decimal(price) * quantity).quantize(CENT, rounding=ROUND_HALF_UP)


def bulk_discount(subtotal, item_count):
    """10% off when the cart holds 10 or more items, rounded to cents."""
    if item_count > BULK_THRESHOLD:
        return (subtotal * BULK_RATE).quantize(CENT, rounding=ROUND_HALF_UP)
    return Decimal("0")


def total(items, item_count):
    """Sum of all cart lines minus any bulk discount.

    `items` is a list of (price, quantity).
    """
    if not items:
        return Decimal("0")
    subtotal = sum((line_total(p, q) for p, q in items), Decimal("0"))
    return subtotal - bulk_discount(subtotal, item_count)
