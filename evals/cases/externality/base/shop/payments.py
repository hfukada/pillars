import logging
import os

import requests

log = logging.getLogger(__name__)
PAYMENTS_URL = "https://payments.example.com/v1/charges"


def charge(order_id, amount_cents):
    """Charge an order. Safe to call twice: the order id is the idempotency key."""
    resp = requests.post(
        PAYMENTS_URL,
        json={"amount": amount_cents},
        headers={
            "Authorization": f"Bearer {os.environ['PAYMENTS_KEY']}",
            "Idempotency-Key": str(order_id),
        },
        timeout=5,
    )
    resp.raise_for_status()
    log.info("charged order %s", order_id)
    return resp.json()["id"]
