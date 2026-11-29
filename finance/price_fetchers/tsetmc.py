import logging
import time
from decimal import Decimal

import requests

from .base import BasePriceFetcher

logger = logging.getLogger(__name__)

TSETMC_CLOSING_PRICE_URL = "https://cdn.tsetmc.com/api/ClosingPrice/GetClosingPriceInfo/{ins_code}"

# TSETMC instrument codes (insCode) of exchange-traded commodity funds.
ALTON_INS_CODE = "28374437855144739"  # آلتون — صندوق کالای آسمان (gold)
MESGUN_INS_CODE = "36255121262639515"  # مسگون — صندوق بخشی گستره فیروزه (copper)
SIMIN_INS_CODE = "33761569293467411"  # سیمین — صندوق نقره سیمین هوبر (silver)
NAB_INS_CODE = "30582275818828857"  # ناب — صندوق پشتوانه طلا نهایت‌نگر (gold)

_ATTEMPTS = 3


class TsetmcFundPriceFetcher(BasePriceFetcher):
    """Closing price (قیمت پایانی) of a TSE-traded fund unit from TSETMC. API is in RIAL; returns Toman.

    TSETMC intermittently answers with an empty body, so a fetch is retried a few times.
    """

    def __init__(self, ins_code: str) -> None:
        self._ins_code = ins_code

    @property
    def url(self) -> str:
        return TSETMC_CLOSING_PRICE_URL.format(ins_code=self._ins_code)

    def fetch_price(self) -> Decimal | None:
        for attempt in range(_ATTEMPTS):
            if attempt:
                time.sleep(1)
            try:
                resp = requests.get(self.url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
                resp.raise_for_status()
                info = (resp.json() or {}).get("closingPriceInfo") or {}
            except (requests.RequestException, ValueError) as e:
                logger.info("TSETMC %s attempt %d failed: %s", self._ins_code, attempt + 1, e)
                continue
            raw = info.get("pClosing")
            if not raw:
                logger.info("TSETMC %s attempt %d: no pClosing", self._ins_code, attempt + 1)
                continue
            try:
                return Decimal(str(raw)) / 10
            except Exception as e:
                logger.warning("TSETMC %s invalid pClosing %r: %s", self._ins_code, raw, e)
                return None
        logger.warning("TSETMC fund %s price fetch failed after %d attempts", self._ins_code, _ATTEMPTS)
        return None
