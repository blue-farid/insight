"""
Scheduled update jobs: fetch prices and persist USDT rate, items' last_price, and price history.
Run manually via management command or every 6h via the runapscheduler process.
"""
from __future__ import annotations

import logging

from django.utils import timezone

from finance.enums import ItemType
from finance.models import Item, PriceHistory, UsdtTomanRate
from finance.services.price_service import get_current_price, get_final_price

logger = logging.getLogger(__name__)


def update_usdt_rate() -> bool:
    """Fetch current USDT price (Toman per 1 USDT) and save to UsdtTomanRate. Returns True if saved."""
    price = get_current_price(ItemType.USDT)
    if price is None:
        logger.warning("Finance job: could not fetch USDT price.")
        return False
    UsdtTomanRate.objects.create(rate=price)
    logger.info("Finance job: USDT rate saved: 1 USDT = %s Toman.", price)
    return True


def update_all_items_last_prices() -> int:
    """
    For every Item, fetch current price and set last_price = price × factor × stock.
    Returns the number of items updated.
    """
    updated = 0
    for item in Item.objects.select_related("user").iterator():
        final = get_final_price(item)
        if final is not None:
            item.last_price = final
            item.save(update_fields=["last_price"])
            updated += 1
    if updated:
        logger.info("Finance job: updated last_price for %s item(s).", updated)
    return updated


def record_today_price_history() -> int:
    """
    For each item that has a last_price, ensure PriceHistory has a row for today.
    Returns the number of new records created.
    """
    today = timezone.now().date()
    created = 0
    items = Item.objects.exclude(last_price__isnull=True).exclude(last_price=0)
    for item in items:
        if not PriceHistory.objects.filter(date=today, item=item).exists():
            PriceHistory.objects.create(date=today, item=item, price=item.last_price)
            created += 1
    if created:
        logger.info("Finance job: recorded price history for %s item(s) for today.", created)
    return created


def run_all_finance_updates() -> dict:
    """
    Run all fetch/update jobs: USDT rate, all items' last_price, and today's price history.
    Returns a small dict with counts/status for logging.
    """
    usdt_ok = update_usdt_rate()
    updated_items = update_all_items_last_prices()
    history_created = record_today_price_history()
    return {
        "usdt_saved": usdt_ok,
        "items_updated": updated_items,
        "history_created": history_created,
    }
