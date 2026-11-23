import json
import logging
import re
from decimal import Decimal

import requests

from .base import BasePriceFetcher

logger = logging.getLogger(__name__)

BAMA_PRICE_URL = "https://bama.ir/price/{slug}"
BAMA_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "accept-language": "fa,en-US;q=0.9,en;q=0.8",
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"
    ),
}
MARKET_PROVIDER = "قیمت بازار"  # vs "قیمت کارخانه" (factory price)
_NUXT_DATA_RE = re.compile(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S)

def used_car_price(zero_price: Decimal, item) -> Decimal:
    """
    Zero-km market price minus the item's mileage discount, all from the item's fields
    (percentages): min(used_base_drop_pct + used_drop_per_1000km_pct × km / 1000,
    used_max_drop_pct). 0 km means a zero car, no discount.
    """
    km = int(getattr(item, "mileage_km", 0) or 0)
    if km <= 0:
        return zero_price
    base = Decimal(getattr(item, "used_base_drop_pct", 0) or 0)
    per_1000 = Decimal(getattr(item, "used_drop_per_1000km_pct", 0) or 0)
    cap = Decimal(getattr(item, "used_max_drop_pct", 100) or 0)
    drop_pct = min(max(base + per_1000 * Decimal(km) / 1000, Decimal(0)), cap, Decimal(100))
    return zero_price * (1 - drop_pct / 100)


class BamaCarPriceFetcher(BasePriceFetcher):
    """
    Zero-km market price (Toman) of one car trim and model year from bama.ir/price/<slug>.

    The page is server-rendered Nuxt; the price cards (market and factory, one per model
    year) are in the __NUXT_DATA__ payload, a flat array where objects hold indexes into it.
    fetch_price() is the zero-km price; the item's mileage is applied in adjust_for_item().
    """

    def __init__(self, slug: str, model_year: int) -> None:
        self._slug = slug
        self._model_year = model_year

    @property
    def url(self) -> str:
        return BAMA_PRICE_URL.format(slug=self._slug)

    def fetch_price(self) -> Decimal | None:
        try:
            resp = requests.get(self.url, headers=BAMA_HEADERS, timeout=15)
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.warning("Bama %s price fetch failed: %s", self._slug, e)
            return None
        m = _NUXT_DATA_RE.search(resp.text)
        if not m:
            logger.warning("Bama %s: __NUXT_DATA__ not found in page", self._slug)
            return None
        try:
            data = json.loads(m.group(1))
        except ValueError as e:
            logger.warning("Bama %s: invalid __NUXT_DATA__ JSON: %s", self._slug, e)
            return None

        def resolve(v):
            return data[v] if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(data) else v

        for node in data:
            if not isinstance(node, dict) or not {"model_year", "price", "price_provider"} <= node.keys():
                continue
            if resolve(node["model_year"]) != self._model_year:
                continue
            if resolve(node["price_provider"]) != MARKET_PROVIDER:
                continue
            price = resolve(node["price"])
            try:
                price = Decimal(str(price))
            except Exception:
                logger.warning("Bama %s %s: invalid price %r", self._slug, self._model_year, price)
                return None
            return price if price > 0 else None
        logger.warning("Bama %s: no market price for model year %s", self._slug, self._model_year)
        return None

    def adjust_for_item(self, price: Decimal, item) -> Decimal:
        return used_car_price(price, item)
