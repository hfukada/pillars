import pytest

from shop.textutil import slugify


@pytest.mark.parametrize("text, expected", [
    ("Blue Mug", "blue-mug"),
    ("  Blue   Mug!  ", "blue-mug"),
    ("", ""),
])
def test_slugify(text, expected):
    assert slugify(text) == expected
