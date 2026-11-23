"""
JSON export/import for finance data (Items, PriceHistory, UsdtTomanRate).
Export produces a single JSON file; import creates records for the current user.
"""
import json
from decimal import Decimal
from datetime import datetime

from django.utils import timezone

from .enums import ItemType
from .models import Item, PriceHistory, UsdtTomanRate

VALID_ITEM_TYPES = {c[0] for c in ItemType.choices}


EXPORT_VERSION = 1


def _decimal_str(value):
    if value is None:
        return None
    return str(value)


def _parse_decimal(value):
    if value is None or value == "":
        return None
    return Decimal(str(value))


def export_items_json(queryset, include_price_history=True, include_usdt_rates=False):
    """
    Export items (and optionally their price history and USDT rates) to a JSON-serializable dict.
    queryset: Item queryset (e.g. filtered by user).
    """
    item_ids = list(queryset.values_list("pk", flat=True))
    items = list(queryset.order_by("pk"))

    payload = {
        "version": EXPORT_VERSION,
        "exported_at": timezone.now().isoformat(),
        "items": [
            {
                "id": obj.pk,
                "name": obj.name,
                "description": obj.description,
                "last_price": _decimal_str(obj.last_price),
                "factor": _decimal_str(obj.factor),
                "stock": obj.stock,
                "blocked_factor": _decimal_str(obj.blocked_factor),
                "blocked_stock": obj.blocked_stock,
                "mileage_km": obj.mileage_km,
                "used_base_drop_pct": _decimal_str(obj.used_base_drop_pct),
                "used_drop_per_1000km_pct": _decimal_str(obj.used_drop_per_1000km_pct),
                "used_max_drop_pct": _decimal_str(obj.used_max_drop_pct),
                "type": obj.type,
            }
            for obj in items
        ],
    }

    if include_price_history and item_ids:
        history = PriceHistory.objects.filter(item_id__in=item_ids).order_by("item_id", "date")
        payload["price_history"] = [
            {
                "item_id": h.item_id,
                "date": h.date.isoformat(),
                "price": _decimal_str(h.price),
            }
            for h in history
        ]
    else:
        payload["price_history"] = []

    if include_usdt_rates:
        rates = UsdtTomanRate.objects.all().order_by("-updated_at")[:100]
        payload["usdt_toman_rates"] = [
            {
                "rate": _decimal_str(r.rate),
                "updated_at": r.updated_at.isoformat(),
            }
            for r in rates
        ]
    else:
        payload["usdt_toman_rates"] = []

    return payload


def import_items_json(user, data, import_price_history=True, import_usdt_rates=False):
    """
    Import from a dict produced by export_items_json (or same structure).
    Creates Items for the given user, then PriceHistory and UsdtTomanRate if requested.
    Returns (created_count, errors).
    """
    if not isinstance(data, dict):
        return 0, ["Invalid JSON: root must be an object."]

    version = data.get("version", 1)
    items_data = data.get("items", [])
    if not isinstance(items_data, list):
        return 0, ["Invalid JSON: 'items' must be an array."]

    # Build old_id -> new Item mapping
    id_map = {}
    created_count = 0
    errors = []

    for row in items_data:
        if not isinstance(row, dict):
            errors.append("Invalid item entry: not an object.")
            continue
        old_id = row.get("id")
        name = (row.get("name") or "").strip()
        if not name:
            errors.append(f"Item id={old_id}: name is required.")
            continue
        raw_type = row.get("type") or "Unknown"
        item_type = raw_type if raw_type in VALID_ITEM_TYPES else "Unknown"
        item = Item(
            user=user,
            name=name,
            description=row.get("description") or "",
            last_price=_parse_decimal(row.get("last_price")),
            factor=_parse_decimal(row.get("factor")) or Decimal("1"),
            stock=row.get("stock") if row.get("stock") is not None else 1,
            # Absent in older exports -> nothing blocked.
            blocked_factor=_parse_decimal(row.get("blocked_factor")) or Decimal("0"),
            blocked_stock=row.get("blocked_stock") or 0,
            mileage_km=row.get("mileage_km") or 0,
            # Absent in older exports -> the model defaults.
            **{
                f: v for f in ("used_base_drop_pct", "used_drop_per_1000km_pct", "used_max_drop_pct")
                if (v := _parse_decimal(row.get(f))) is not None
            },
            type=item_type,
        )
        item.save()
        if old_id is not None:
            id_map[old_id] = item
        created_count += 1

    if import_price_history and created_count:
        history_data = data.get("price_history") or []
        if isinstance(history_data, list):
            for row in history_data:
                if not isinstance(row, dict):
                    continue
                old_item_id = row.get("item_id")
                new_item = id_map.get(old_item_id) if old_item_id is not None else None
                if not new_item:
                    continue
                date_str = row.get("date")
                price = _parse_decimal(row.get("price"))
                if not date_str or price is None:
                    continue
                try:
                    date = datetime.strptime(date_str[:10], "%Y-%m-%d").date()
                except ValueError:
                    continue
                if not PriceHistory.objects.filter(date=date, item=new_item).exists():
                    PriceHistory.objects.create(date=date, item=new_item, price=price)

    if import_usdt_rates:
        rates_data = data.get("usdt_toman_rates") or []
        if isinstance(rates_data, list):
            for row in rates_data:
                if not isinstance(row, dict):
                    continue
                rate = _parse_decimal(row.get("rate"))
                if rate is None:
                    continue
                UsdtTomanRate.objects.create(rate=rate)

    return created_count, errors
