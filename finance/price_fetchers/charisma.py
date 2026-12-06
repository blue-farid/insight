import json
import logging
import re
from decimal import Decimal

import requests

from .base import BasePriceFetcher

logger = logging.getLogger(__name__)

CHARISMA_PLAN_CALCULATOR_URL = (
    "https://webapi.charisma.ir/api/Plan/plan-calculator-info-by-id"
)
# The public plan page (e.g. /plans/silver) server-renders the same calculator info into
# __NEXT_DATA__. webapi.charisma.ir stopped answering from some networks (connect timeouts
# since 2026-11-29) while charisma.ir still loads, so the page is tried first.
CHARISMA_PLAN_PAGE_URL = "https://charisma.ir/plans/{slug}"
_NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S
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
    page_slug = ""

    def __init__(self, plan_id: str) -> None:
        self._plan_id = plan_id

    @property
    def url(self) -> str:
        return f"{CHARISMA_PLAN_CALCULATOR_URL}?planId={self._plan_id}"

    @property
    def page_url(self) -> str:
        return CHARISMA_PLAN_PAGE_URL.format(slug=self.page_slug)

    def fetch_price(self) -> Decimal | None:
        last_price = self._last_price_from_page() if self.page_slug else None
        if last_price is None:
            last_price = self._last_price_from_api()
        if last_price is None:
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

    def _last_price_from_page(self):
        """lastPrice (RIAL) from the plan page's server-rendered __NEXT_DATA__, or None."""
        try:
            resp = requests.get(self.page_url, timeout=CHARISMA_TIMEOUT)
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.warning("Charisma %s plan page fetch failed: %s", self.metal, e)
            return None
        m = _NEXT_DATA_RE.search(resp.text)
        try:
            solution = json.loads(m.group(1))["props"]["pageProps"]["solutionData"]
            if solution.get("id") != self._plan_id:
                logger.warning(
                    "Charisma %s plan page is for plan %r, expected %r",
                    self.metal, solution.get("id"), self._plan_id,
                )
                return None
            return solution["calculatorInformation"]["lastPrice"]
        except (AttributeError, ValueError, KeyError, TypeError) as e:
            logger.warning("Charisma %s plan page has no lastPrice: %r", self.metal, e)
            return None

    def _last_price_from_api(self):
        """lastPrice (RIAL) from the webapi calculator endpoint, or None."""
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
        return last_price


class CharismaSilverPriceFetcher(CharismaPlanPriceFetcher):
    """Silver (نقره) plan."""

    metal = "silver"
    page_slug = "silver"

    def __init__(self, plan_id: str = SILVER_PLAN_ID) -> None:
        super().__init__(plan_id)


class CharismaCopperPriceFetcher(CharismaPlanPriceFetcher):
    """Copper (مس) plan."""

    metal = "copper"
    page_slug = "copper"

    def __init__(self, plan_id: str = COPPER_PLAN_ID) -> None:
        super().__init__(plan_id)
