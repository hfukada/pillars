import logging
import os

import requests

log = logging.getLogger(__name__)
RATES_URL = "https://rates.example.com/v2/quote"
TRACKING_URL = "https://rates.example.com/v2/track"


def quote(postcode, weight_grams):
    """Shipping price in cents for a parcel."""
    key = os.environ["RATES_KEY"]
    resp = requests.get(
        RATES_URL,
        params={"postcode": postcode, "weight": weight_grams},
        headers={"Authorization": f"Bearer {key}"},
    )
    if resp.status_code != 200:
        log.error("rate lookup failed: status=%s key=%s", resp.status_code, key)
        resp.raise_for_status()
    return resp.json()["price_cents"]


def tracking_status(tracking_id):
    """Current status of a shipment. Read-only, so one retry is safe."""
    headers = {"Authorization": f"Bearer {os.environ['RATES_KEY']}"}
    for attempt in range(2):
        try:
            resp = requests.get(f"{TRACKING_URL}/{tracking_id}", headers=headers, timeout=5)
            resp.raise_for_status()
            return resp.json()["status"]
        except requests.ConnectionError:
            if attempt == 1:
                raise
