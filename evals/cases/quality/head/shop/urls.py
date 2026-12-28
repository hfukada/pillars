import re


def _clean(name):
    name = name.lower()
    name = re.sub(r"[^a-z0-9]+", "-", name)
    return name.strip("-")


def product_url(product_id, name):
    """Canonical product page path, e.g. /p/42-blue-mug."""
    return f"/p/{product_id}-{_clean(name)}"
