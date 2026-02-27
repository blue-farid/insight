import logging
from decimal import Decimal

import requests

from .base import BasePriceFetcher

logger = logging.getLogger(__name__)

TABDEAL_DYNAMIC_INFO_URL = "https://api-web.tabdeal.org/r/plots/currencies/dynamic-info/"


class TabdealPriceFetcher(BasePriceFetcher):
    """Fetches current price (in IRT) for a currency from Tabdeal dynamic-info API."""

    def __init__(self, symbol: str, quote: str = "IRT") -> None:
        self._symbol = symbol
        self._quote = quote

    @property
    def url(self) -> str:
        return TABDEAL_DYNAMIC_INFO_URL

    def fetch_price(self) -> Decimal | None:
        try:
            resp = requests.get(self.url, timeout=10)
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.warning("Tabdeal %s/%s price fetch failed: %s", self._symbol, self._quote, e)
            return None
        try:
            data = resp.json()
        except ValueError as e:
            logger.warning("Tabdeal %s/%s invalid JSON: %s", self._symbol, self._quote, e)
            return None
        currencies = (data or {}).get("currencies", {})
        symbol_data = currencies.get(self._symbol)
        if symbol_data is None:
            logger.warning("Tabdeal currency %s not found in response", self._symbol)
            return None
        quote_data = symbol_data.get(self._quote)
        if quote_data is None:
            logger.warning("Tabdeal %s/%s pair not found in response", self._symbol, self._quote)
            return None
        price_str = quote_data.get("price")
        if price_str is None:
            logger.warning("Tabdeal %s/%s price key not found", self._symbol, self._quote)
            return None
        try:
            return Decimal(str(price_str))
        except Exception as e:
            logger.warning(
                "Tabdeal %s/%s invalid price value %r: %s",
                self._symbol,
                self._quote,
                price_str,
                e,
            )
            return None
