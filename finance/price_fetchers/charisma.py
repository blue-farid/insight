import logging
from decimal import Decimal

import requests

from .base import BasePriceFetcher

logger = logging.getLogger(__name__)

CHARISMA_PLAN_CALCULATOR_URL = (
    "https://webapi.charisma.ir/api/Plan/plan-calculator-info-by-id"
)

# Charisma plan IDs (prices come back in RIAL; we divide by 10 for Toman)
SILVER_PLAN_ID = "04689a46-3eff-45d4-a070-f83f7d4d20d8"
COPPER_PLAN_ID = "4f2b9d7c-6a13-4e8f-b5c2-91d7a3e6c4f8"

# webapi.charisma.ir is slow: replies usually take 2-4s but can take 20s+.
# (connect, read) seconds; a read timeout is retried this many extra times.
CHARISMA_TIMEOUT = (5, 30)
CHARISMA_TIMEOUT_RETRIES = 1


class CharismaPlanPriceFetcher(BasePriceFetcher):
    """Fetches a Charisma investment plan's price. lastPrice is in RIAL; divide by 10 for Toman."""

    metal = "plan"

    def __init__(self, plan_id: str) -> None:
        self._plan_id = plan_id

    @property
    def url(self) -> str:
        return f"{CHARISMA_PLAN_CALCULATOR_URL}?planId={self._plan_id}"

    def fetch_price(self) -> Decimal | None:
        for attempt in range(CHARISMA_TIMEOUT_RETRIES + 1):
            try:
                resp = requests.get(self.url, timeout=CHARISMA_TIMEOUT)
                resp.raise_for_status()
                break
            except requests.Timeout as e:
                if attempt < CHARISMA_TIMEOUT_RETRIES:
                    continue
                logger.warning("Charisma %s price fetch failed: %s", self.metal, e)
                return None
            except requests.RequestException as e:
                logger.warning("Charisma %s price fetch failed: %s", self.metal, e)
                return None
        try:
            data = resp.json()
        except ValueError as e:
            logger.warning("Charisma %s invalid JSON: %s", self.metal, e)
            return None
        last_price = (data or {}).get("lastPrice")
        if last_price is None:
            logger.warning("Charisma %s lastPrice not found in response", self.metal)
            return None
        try:
            # API returns price in RIAL; remove one digit (divide by 10)
            # e.g. 5168584.32 -> 516858.432
            return Decimal(str(last_price)) / 10
        except Exception as e:
            logger.warning(
                "Charisma %s invalid lastPrice value %r: %s",
                self.metal,
                last_price,
                e,
            )
            return None


class CharismaSilverPriceFetcher(CharismaPlanPriceFetcher):
    """Silver (نقره) plan."""

    metal = "silver"

    def __init__(self, plan_id: str = SILVER_PLAN_ID) -> None:
        super().__init__(plan_id)


class CharismaCopperPriceFetcher(CharismaPlanPriceFetcher):
    """Copper (مس) plan."""

    metal = "copper"

    def __init__(self, plan_id: str = COPPER_PLAN_ID) -> None:
        super().__init__(plan_id)
