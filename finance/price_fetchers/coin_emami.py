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
        prices = (data or {}).get("data", {}).get("prices", {})
        current = prices.get(self._price_key, {}).get("current")
        if current is None:
            logger.warning("NerkhCoin %s.current not found in response", self._price_key)
            return None
        try:
            return Decimal(str(current))
        except Exception as e:
            logger.warning("NerkhCoin %s invalid current value %r: %s", self._price_key, current, e)
            return None
