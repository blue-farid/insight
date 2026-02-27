import logging
from decimal import Decimal

import requests

from .base import BasePriceFetcher

logger = logging.getLogger(__name__)

MOFID_FUND_ETF_URL = "https://api-mofidapp.emofid.com/web/Fund/Anonymous/api/v1/General/FundAndEtfs"

# Fund code for عیار (Ayar) in Mofid API
AYAR_FUND_CODE = "IRTKMOFD0001"


class MofidAyarPriceFetcher(BasePriceFetcher):
    """Fetches current redemption NAV for Ayar fund (عیار) from Mofid API. Price is in RIAL; divide by 10 for target unit."""

    def __init__(self, fund_code: str = AYAR_FUND_CODE) -> None:
        self._fund_code = fund_code

    @property
    def url(self) -> str:
        return MOFID_FUND_ETF_URL

    def fetch_price(self) -> Decimal | None:
        try:
            resp = requests.get(self.url, timeout=15)
            resp.raise_for_status()
        except requests.RequestException as e:
            logger.warning("Mofid Ayar fund price fetch failed: %s", e)
            return None
        try:
            data = resp.json()
        except ValueError as e:
            logger.warning("Mofid Ayar invalid JSON: %s", e)
            return None
        items = (data or {}).get("data", {}).get("items") or []
        for item in items:
            if item.get("fundCode") == self._fund_code:
                raw = item.get("redemptionNav")
                if raw is None:
                    logger.warning("Mofid fund %s has no redemptionNav", self._fund_code)
                    return None
                try:
                    # API returns price in RIAL; divide by 10 (same as Silver)
                    return Decimal(str(raw)) / 10
                except Exception as e:
                    logger.warning(
                        "Mofid fund %s invalid redemptionNav %r: %s",
                        self._fund_code,
                        raw,
                        e,
                    )
                    return None
        logger.warning("Mofid fund %s not found in response", self._fund_code)
        return None
