from shop.cart import total


def order_summary(items):
    """Text shown on the confirmation page."""
    return f"{len(items)} lines, total {total(items)}"
