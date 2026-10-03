import logging
from decimal import Decimal

import requests

from .base import BasePriceFetcher

logger = logging.getLogger(__name__)

NERKH_COIN_URL = "https://live.nerkh.io/api/prices?type=COIN"


class NerkhCoinPriceFetcher(BasePriceFetcher):
    """Fetches current price for a coin from nerkh.io COIN API by price key (e.g. SEKE_EMAMI, SEKE_ROB)."""

    def __init__(self, price_key: str) -> None:
        self._price_key = price_key

    @property
    def url(self) -> str:
        return NERKH_COIN_URL

    def fetch_price(self) -> Decimal | None:
        try:
            resp = requests.get(self.url, timeout=10)
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.warning("NerkhCoin %s price fetch failed: %s", self._price_key, e)
            return None
        try:
            data = resp.json()
        except ValueError as e:
            logger.warning("NerkhCoin %s invalid JSON: %s", self._price_key, e)
            return None
        current = _find_current(data or {}, self._price_key)
        if current is None:
            logger.warning("NerkhCoin %s.current not found in response", self._price_key)
            return None
        try:
            return Decimal(str(current))
        except Exception as e:
            logger.warning("NerkhCoin %s invalid current value %r: %s", self._price_key, current, e)
            return None


def _find_current(data: dict, price_key: str):
    """Look up `price_key`'s current price in either response shape.

    Old: {"data": {"prices": {KEY: {...}}}}. New: grouped at the top level,
    e.g. {"gold": {"GOLD18K": {...}}, "coin": {"SEKE_EMAMI": {...}}, ...}.
    """
    groups = [(data.get("data") or {}).get("prices") or {}]
    groups += [v for k, v in data.items() if k != "sparklines" and isinstance(v, dict)]
    for group in groups:
        entry = group.get(price_key)
        if isinstance(entry, dict) and entry.get("current") is not None:
            return entry["current"]
    return None
