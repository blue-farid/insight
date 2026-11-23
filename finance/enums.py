from django.db import models


class ItemType(models.TextChoices):
    GOLD_BAR_18 = "GoldBar18", "Gold 18k"
    GOLD_24K = "Gold24k", "Gold 24k"
    COIN_EMAMI = "CoinEmami", "Coin-Emami"
    COIN_ROB = "CoinRob", "Coin-Rob"
    COIN_NIM = "CoinNim", "Coin-Nim"
    COIN_BAHAR = "CoinBahar", "Coin-Bahar"
    COIN_PRS100 = "CoinPrs100", "Coin PRS 100"
    COIN_PRS400 = "CoinPrs400", "Coin PRS 400"
    BTC = "BTC", "Bitcoin"
    USDT = "USDT", "Tether"
    XAUT = "XAUT", "Tether Gold"
    TON = "TON", "Toncoin"
    SILVER = "Silver", "Silver"
    COPPER = "Copper", "Copper"
    AYAR_FUND = "AyarFund", "Ayar Fund (عیار)"
    UNKNOWN = "Unknown", "Unknown (manual)"
    CAR = "Car", "Car (manual)"
    PEUGEOT_207_AT_1404 = "Peugeot207AT1404", "Peugeot 207 AT TU5P 1404 (bama)"
    Toman = "Toman", "Toman (manual)"
