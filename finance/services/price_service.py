from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from finance.enums import ItemType
from finance.price_fetchers.registry import get_fetcher

if TYPE_CHECKING:
    from finance.models import Item


def get_current_price(item_or_type: Item | ItemType) -> Decimal | None:
    """
    Return the current price for the given Item or ItemType by delegating
    to the registered fetcher for that type.
    """
    if hasattr(item_or_type, 'type'):
        item_type = item_or_type.type
        if isinstance(item_type, str):
            try:
                item_type = ItemType(item_type)
            except ValueError:
                return None
    else:
        item_type = item_or_type
    fetcher = get_fetcher(item_type)
    if fetcher is None:
        return None
    price = fetcher.fetch_price()
    if price is None or not hasattr(item_or_type, 'type'):
        return price
    return fetcher.adjust_for_item(price, item_or_type)


def get_final_price(item: Item) -> Decimal | None:
    """
    Return current price × item.factor × item.stock for the given Item, or None if price unavailable.
    """
    price = get_current_price(item)
    if price is None:
        return None
    factor = getattr(item, 'factor', 1) or 1
    stock = getattr(item, 'stock', 1) or 1
    return price * factor * stock
