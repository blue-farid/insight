from finance.enums import ItemType
from finance.price_fetchers.bama import BamaCarPriceFetcher
from finance.price_fetchers.base import BasePriceFetcher
from finance.price_fetchers.charisma import (
    CharismaCopperPriceFetcher,
    CharismaSilverPriceFetcher,
)
from finance.price_fetchers.coin_emami import NerkhCoinPriceFetcher
from finance.price_fetchers.mofid import MofidAyarPriceFetcher
from finance.price_fetchers.tabdeal import TabdealPriceFetcher
from finance.price_fetchers.tsetmc import (
    ALTON_INS_CODE,
    MESGUN_INS_CODE,
    NAB_INS_CODE,
    SIMIN_INS_CODE,
    TsetmcFundPriceFetcher,
)

_REGISTRY: dict[ItemType, BasePriceFetcher] = {
    ItemType.GOLD_BAR_18: NerkhCoinPriceFetcher("GOLD18K"),
    ItemType.GOLD_24K: NerkhCoinPriceFetcher("GOLD24K"),
    ItemType.COIN_EMAMI: NerkhCoinPriceFetcher("SEKE_EMAMI"),
    ItemType.COIN_ROB: NerkhCoinPriceFetcher("SEKE_ROB"),
    ItemType.COIN_NIM: NerkhCoinPriceFetcher("SEKE_NIM"),
    ItemType.COIN_BAHAR: NerkhCoinPriceFetcher("SEKE_BAHAR"),
    ItemType.COIN_PRS100: NerkhCoinPriceFetcher("SEKE_PRS100"),
    ItemType.COIN_PRS400: NerkhCoinPriceFetcher("SEKE_PRS400"),
    ItemType.BTC: TabdealPriceFetcher("BTC"),
    ItemType.USDT: TabdealPriceFetcher("USDT"),
    ItemType.XAUT: TabdealPriceFetcher("XAUT"),
    ItemType.TON: TabdealPriceFetcher("GRAM"),  # Toncoin, rebranded to GRAM
    ItemType.SILVER: CharismaSilverPriceFetcher(),
    ItemType.COPPER: CharismaCopperPriceFetcher(),
    ItemType.AYAR_FUND: MofidAyarPriceFetcher(),
    ItemType.ALTON_FUND: TsetmcFundPriceFetcher(ALTON_INS_CODE),
    ItemType.MESGUN_FUND: TsetmcFundPriceFetcher(MESGUN_INS_CODE),
    ItemType.NAB_FUND: TsetmcFundPriceFetcher(NAB_INS_CODE),
    ItemType.SIMIN_FUND: TsetmcFundPriceFetcher(SIMIN_INS_CODE),
    ItemType.PEUGEOT_207_AT_1404: BamaCarPriceFetcher("peugeot_207_attu5p", model_year=1404),
}


def get_fetcher(item_type: ItemType) -> BasePriceFetcher | None:
    """Return the price fetcher for the given item type, or None if not registered."""
    return _REGISTRY.get(item_type)
