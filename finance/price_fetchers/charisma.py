import logging
from decimal import Decimal

import requests

from .base import BasePriceFetcher

logger = logging.getLogger(__name__)

CHARISMA_PLAN_CALCULATOR_URL = (
    "https://webapi.charisma.ir/api/Plan/plan-calculator-info-by-id"
)

# Charisma plan ID for silver (price in RIAL; we convert to target unit by dividing by 10)
SILVER_PLAN_ID = "04689a46-3eff-45d4-a070-f83f7d4d20d8"


class CharismaSilverPriceFetcher(BasePriceFetcher):
    """Fetches silver price from Charisma API. lastPrice is in RIAL; divide by 10 for target unit."""

    def __init__(self, plan_id: str = SILVER_PLAN_ID) -> None:
        self._plan_id = plan_id

    @property
    def url(self) -> str:
        return f"{CHARISMA_PLAN_CALCULATOR_URL}?planId={self._plan_id}"

    def fetch_price(self) -> Decimal | None:
        try:
            resp = requests.get(self.url, timeout=10)
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.warning("Charisma silver price fetch failed: %s", e)
            return None
        try:
            data = resp.json()
        except ValueError as e:
            logger.warning("Charisma silver invalid JSON: %s", e)
            return None
        last_price = (data or {}).get("lastPrice")
        if last_price is None:
            logger.warning("Charisma silver lastPrice not found in response")
            return None
        try:
            # API returns price in RIAL; remove one digit (divide by 10)
            # e.g. 5168584.32 -> 516858.432
            return Decimal(str(last_price)) / 10
        except Exception as e:
            logger.warning(
                "Charisma silver invalid lastPrice value %r: %s",
                last_price,
                e,
            )
            return None
