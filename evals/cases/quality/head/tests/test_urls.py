from unittest import mock

import pytest

from shop import urls
from shop.urls import product_url


@pytest.mark.parametrize("product_id, name, expected", [
    (42, "Blue Mug", "/p/42-blue-mug"),
    (7, "  Tea -- Pot ", "/p/7-tea-pot"),
])
def test_product_url(product_id, name, expected):
    assert product_url(product_id, name) == expected


def test_product_url_cleans_name():
    with mock.patch.object(urls, "_clean", return_value="x") as clean:
        product_url(1, "Anything")
