import copy
import json
from decimal import Decimal, InvalidOperation

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme, urlencode

from .enums import ItemType
from .export_import import export_items_json, import_items_json
from .models import Item, PriceHistory, SavedPlan, TotalSnapshot, UsdtTomanRate
from .services import get_current_price, get_final_price
from .services import db_sync
from .services.rebalance import build_rebalance_plan


def _type_display_name(value):
    return next((label for v, label in ItemType.choices if v == value), value)


# Category groups for the "value by category" pie chart. Every ItemType belongs to exactly
# one category; a type with no natural group is simply its own category. Dict order is the
# display order (CATEGORY_ORDER).
CATEGORY_GROUPS = {
    "Golds": [
        ItemType.GOLD_BAR_18, ItemType.GOLD_24K, ItemType.COIN_EMAMI, ItemType.COIN_ROB,
        ItemType.COIN_NIM, ItemType.COIN_BAHAR, ItemType.COIN_PRS100, ItemType.COIN_PRS400,
        ItemType.XAUT, ItemType.AYAR_FUND, ItemType.ALTON_FUND,
        ItemType.NAB_FUND,
    ],
    "Crypto": [ItemType.BTC, ItemType.TON],
    "Not Rial Money": [ItemType.USDT],
    "Cash": [ItemType.Toman],
    "Silver": [ItemType.SILVER, ItemType.SIMIN_FUND],
    "Copper": [ItemType.COPPER, ItemType.MESGUN_FUND],
    "Unknown": [ItemType.UNKNOWN],
    "Car": [ItemType.CAR, ItemType.PEUGEOT_207_AT_1404],
}
CATEGORY_ORDER = list(CATEGORY_GROUPS)
# Reverse: type value -> category label
TYPE_TO_CATEGORY = {}
for cat_label, type_list in CATEGORY_GROUPS.items():
    for t in type_list:
        TYPE_TO_CATEGORY[t.value] = cat_label


def _currency_context(request):
    """Get display currency from request (toman|usdt), USDT rate, and a converter for templates."""
    display_currency = (request.GET.get("currency") or "toman").strip().lower()
    if display_currency != "usdt":
        display_currency = "toman"
    usdt_rate = UsdtTomanRate.get_latest_rate()
    if display_currency == "usdt" and (usdt_rate is None or usdt_rate <= 0):
        display_currency = "toman"
        usdt_rate = None

    def to_display(value_toman):
        if value_toman is None:
            return None
        if display_currency != "usdt" or usdt_rate is None:
            return float(value_toman)
        return float(value_toman) / float(usdt_rate)

    # Build toggle URL to switch to the other currency (preserve other GET params)
    q = request.GET.copy()
    q["currency"] = "usdt" if display_currency == "toman" else "toman"
    toggle_url = request.path + ("?" + q.urlencode() if q else "")
    toggle_label = "Show in USDT" if display_currency == "toman" else "Show in Toman"

    return {
        "display_currency": display_currency,
        "usdt_rate": usdt_rate,
        "to_display": to_display,
        "currency_label": "USDT" if display_currency == "usdt" else "Toman",
        "toggle_url": toggle_url,
        "toggle_label": toggle_label,
    }


@staff_member_required
def export_json_options_view(request):
    """Show export options (include price history, USDT rates) then redirect to download."""
    if request.method == "POST":
        history = "1" if request.POST.get("include_price_history") == "1" else "0"
        usdt_rates = "1" if request.POST.get("include_usdt_rates") == "1" else "0"
        ids_param = request.POST.get("ids", "").strip()
        q = urlencode({"history": history, "usdt_rates": usdt_rates, **({"ids": ids_param} if ids_param else {})})
        if request.POST.get("as_text") == "1":
            q += "&as_text=1"
        return redirect(reverse("admin:finance_item_export_json") + "?" + q)
    context = {"title": "Export as JSON", "opts": Item._meta}
    return render(request, "admin/finance/item/export_json_options.html", context)


@staff_member_required
def export_json_view(request):
    """Export items (and optional price history / USDT rates) as JSON file."""
    ids_param = request.GET.get("ids", "").strip()
    include_history = request.GET.get("history", "1") == "1"
    include_rates = request.GET.get("usdt_rates", "0") == "1"

    base_qs = Item.objects.filter(user=request.user)
    if ids_param:
        try:
            ids = [int(x) for x in ids_param.split(",") if x.strip()]
            base_qs = base_qs.filter(pk__in=ids)
        except ValueError:
            base_qs = Item.objects.none()

    payload = export_items_json(base_qs, include_price_history=include_history, include_usdt_rates=include_rates)
    if request.GET.get("as_text") == "1":
        # For the mobile app, whose WebView can't save downloads: show it to copy instead.
        context = {"title": "Export as JSON", "opts": Item._meta, "json_text": json.dumps(payload, ensure_ascii=False)}
        return render(request, "admin/finance/item/export_json_text.html", context)
    response = HttpResponse(
        json.dumps(payload, indent=2, ensure_ascii=False),
        content_type="application/json",
    )
    response["Content-Disposition"] = 'attachment; filename="finance-export.json"'
    return response


@staff_member_required
def import_json_view(request):
    """Import items (and optional price history / USDT rates) from uploaded JSON file."""
    if request.method != "POST":
        context = {
            "title": "Import from JSON",
            "opts": Item._meta,
        }
        return render(request, "admin/finance/item/import_json.html", context)

    file = request.FILES.get("json_file")
    # Pasted text is the fallback for the mobile app, whose WebView can't pick files.
    text = request.POST.get("json_text", "").strip()
    if not file and not text:
        messages.error(request, "Please choose a JSON file or paste its contents.")
        context = {"title": "Import from JSON", "opts": Item._meta}
        return render(request, "admin/finance/item/import_json.html", context)

    try:
        data = json.load(file) if file else json.loads(text)
    except json.JSONDecodeError as e:
        messages.error(request, f"Invalid JSON: {e}")
        context = {"title": "Import from JSON", "opts": Item._meta}
        return render(request, "admin/finance/item/import_json.html", context)

    import_history = request.POST.get("import_price_history", "1") == "1"
    import_rates = request.POST.get("import_usdt_rates", "0") == "1"

    created_count, errors = import_items_json(
        request.user,
        data,
        import_price_history=import_history,
        import_usdt_rates=import_rates,
    )

    if errors:
        for err in errors[:10]:
            messages.warning(request, err)
        if len(errors) > 10:
            messages.warning(request, f"... and {len(errors) - 10} more errors.")
    if created_count:
        messages.success(request, f"Imported {created_count} item(s).")
    elif not errors:
        messages.info(request, "No items found in the file or nothing to import.")

    return redirect(reverse("admin:finance_item_changelist"))


@staff_member_required
def update_usdt_price_view(request):
    """Fetch current USDT price (Toman per 1 USDT) and save to UsdtTomanRate."""
    price = get_current_price(ItemType.USDT)
    if price is None:
        messages.error(request, "Could not fetch USDT price. Check network or try again later.")
    else:
        UsdtTomanRate.objects.create(rate=price)
        messages.success(request, f"USDT price updated: 1 USDT = {price:,.0f} Toman. Saved.")
    # Go back to the page the button was on (e.g. Sum last prices), not always the list.
    next_url = request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect(reverse("admin:finance_item_changelist"))


def _category_breakdown_no_car(type_sums, to_display):
    """
    Category rows (with a per-type split) for ``{type_value: value}``, Car left out.
    Percentages are of the no-Car total, so a multi-type category like Golds can be
    read as e.g. Gold 18k 5% + Coin-Emami 3%.
    """
    sums = {t: v for t, v in type_sums.items() if TYPE_TO_CATEGORY.get(t) != "Car" and v > 0}
    total = sum(sums.values())
    by_cat = {}
    for t, v in sums.items():
        cat = TYPE_TO_CATEGORY.get(t) or _type_display_name(t)
        by_cat.setdefault(cat, []).append((t, v))
    order = CATEGORY_ORDER + sorted(c for c in by_cat if c not in CATEGORY_ORDER)
    rows = []
    for cat in order:
        if cat not in by_cat:
            continue
        cat_sum = sum(v for _, v in by_cat[cat])
        rows.append({
            "label": cat,
            "value": to_display(cat_sum),
            "percentage": round(cat_sum / total * 100, 1) if total else 0,
            "subitems": [
                {
                    "label": _type_display_name(t),
                    "value": to_display(v),
                    "percentage": round(v / total * 100, 1) if total else 0,
                }
                for t, v in sorted(by_cat[cat], key=lambda r: -r[1])
            ],
        })
    return rows


def _breakdown_rows(sums, to_display, order=None):
    """``[{label, value, percentage}]`` for ``{label: toman}``, zero rows dropped.

    ``order`` lists labels to show first (the rest follow by value); without it rows are
    sorted by value, largest first.
    """
    total = sum(sums.values())
    labels = sorted((k for k, v in sums.items() if v > 0), key=lambda k: -sums[k])
    if order:
        labels = [k for k in order if sums.get(k, 0) > 0] + [k for k in labels if k not in order]
    return [
        {
            "label": label,
            "value": to_display(sums[label]),
            "percentage": round(sums[label] / total * 100, 1) if total else 0,
        }
        for label in labels
    ]


def _by_category(type_sums):
    cat_sums = {}
    for t, v in type_sums.items():
        cat = TYPE_TO_CATEGORY.get(t) or _type_display_name(t)
        cat_sums[cat] = cat_sums.get(cat, 0.0) + v
    return cat_sums


def _parse_what_if(request, usdt_rate):
    """
    Hypothetical buys with new outside money, from repeated ``wi_type`` / ``wi_amount`` /
    ``wi_cur`` query params (zipped by position). Returns ``(buys, errors)``; each buy is
    ``{type, label, amount, currency, toman}``. Rows with no amount are skipped silently.
    """
    types = request.GET.getlist("wi_type")
    amounts = request.GET.getlist("wi_amount")
    curs = request.GET.getlist("wi_cur")
    valid_types = {v for v, _ in ItemType.choices}
    buys, errors = [], []
    for i, raw in enumerate(amounts):
        raw = (raw or "").replace(",", "").strip()
        if not raw:
            continue
        t = types[i] if i < len(types) else ""
        cur = (curs[i] if i < len(curs) else "toman").lower()
        if t not in valid_types:
            errors.append(f"Row {i + 1}: pick what to buy.")
            continue
        try:
            amount = Decimal(raw)
        except InvalidOperation:
            errors.append(f"Row {i + 1}: “{raw}” is not a number.")
            continue
        if amount <= 0:
            errors.append(f"Row {i + 1}: amount must be positive.")
            continue
        if cur == "usdt":
            if not usdt_rate or usdt_rate <= 0:
                errors.append(f"Row {i + 1}: no USDT rate stored, can't convert from USDT.")
                continue
            toman = float(amount) * float(usdt_rate)
        else:
            cur = "toman"
            toman = float(amount)
        buys.append({
            "type": t, "label": _type_display_name(t), "amount": amount,
            "currency": cur, "toman": toman,
        })
    return buys, errors


@staff_member_required
def sum_last_prices_view(request):
    """
    Admin view: sum all last_price values for current user's items (no fetching).

    With ``wi_*`` params it is a what-if: the given buys are new outside money added on top
    of the portfolio, in memory only. Charts show the result; the comparison table shows
    each category before and after.
    """
    cc = _currency_context(request)
    to_display = cc["to_display"]

    items = list(
        Item.objects.filter(user=request.user).exclude(last_price__isnull=True).exclude(last_price=0)
    )
    # {type_value: toman}, once on full values and once with blocked parts removed.
    before_sums, free_sums = {}, {}
    for item in items:
        before_sums[item.type] = before_sums.get(item.type, 0.0) + float(item.last_price)
        free_sums[item.type] = free_sums.get(item.type, 0.0) + (
            float(item.last_price) - item.blocked_value
        )

    buys, what_if_errors = _parse_what_if(request, cc["usdt_rate"])
    type_sums = dict(before_sums)
    for buy in buys:
        # New money is never blocked, so it lands in the free sums too.
        type_sums[buy["type"]] = type_sums.get(buy["type"], 0.0) + buy["toman"]
        free_sums[buy["type"]] = free_sums.get(buy["type"], 0.0) + buy["toman"]
    before_total = sum(before_sums.values())
    total = sum(type_sums.values())

    type_breakdown = [
        {**row, "label": _type_display_name(row["label"])}
        for row in _breakdown_rows(type_sums, to_display)
    ]
    category_breakdown = _breakdown_rows(_by_category(type_sums), to_display, CATEGORY_ORDER)

    # Category breakdown excluding Car, once on full values and once with blocked parts
    # removed, so the last chart shows only what's actually free.
    category_breakdown_no_car = _category_breakdown_no_car(type_sums, to_display)
    category_breakdown_no_car_free = _category_breakdown_no_car(free_sums, to_display)
    has_blocked = any(i.free_fraction < 1.0 for i in items)
    no_car_sections = [
        {
            "id": "categoryNoCarPieChart",
            "title": "Value by category (excluding Car)",
            "note": "Same categories; Car items excluded from total.",
            "rows": category_breakdown_no_car,
        }
    ]
    if has_blocked:
        no_car_sections.append({
            "id": "categoryNoCarFreePieChart",
            "title": "Value by category (excluding Car and blocked)",
            "note": "Same as above, with the blocked part of every item left out.",
            "rows": category_breakdown_no_car_free,
        })

    # Before/after per category, only when there's something to compare.
    what_if_rows = []
    if buys:
        before_cats, after_cats = _by_category(before_sums), _by_category(type_sums)
        for cat in CATEGORY_ORDER + sorted(c for c in after_cats if c not in CATEGORY_ORDER):
            b, a = before_cats.get(cat, 0.0), after_cats.get(cat, 0.0)
            if not (b or a):
                continue
            b_pct = b / before_total * 100 if before_total else 0
            a_pct = a / total * 100 if total else 0
            what_if_rows.append({
                "label": cat,
                "before": to_display(b), "before_pct": round(b_pct, 1),
                "after": to_display(a), "after_pct": round(a_pct, 1),
                "delta": to_display(a - b), "delta_pct": round(a_pct - b_pct, 1),
            })

    # Form rows: the current buys plus one empty row to add another.
    default_cur = cc["display_currency"]
    what_if_form = [
        {"type": b["type"], "amount": b["amount"], "currency": b["currency"]} for b in buys
    ] + [{"type": "", "amount": "", "currency": default_cur}]
    keep = request.GET.copy()
    for k in ("wi_type", "wi_amount", "wi_cur"):
        keep.pop(k, None)
    what_if_clear_url = request.path + ("?" + keep.urlencode() if keep else "")

    items_display = [(item, to_display(item.last_price)) for item in items]
    context = {
        "title": "Sum last prices",
        "items_display": items_display,
        "total_value": to_display(total),
        "before_total_value": to_display(before_total),
        "added_value": to_display(total - before_total),
        "what_if": bool(buys),
        "what_if_buys": [{**b, "display": to_display(b["toman"])} for b in buys],
        "what_if_errors": what_if_errors,
        "what_if_rows": what_if_rows,
        "what_if_form": what_if_form,
        "what_if_clear_url": what_if_clear_url,
        "item_type_choices": ItemType.choices,
        "type_breakdown": type_breakdown,
        "type_breakdown_json": json.dumps(type_breakdown),
        "category_breakdown": category_breakdown,
        "category_breakdown_json": json.dumps(category_breakdown),
        "category_breakdown_no_car": category_breakdown_no_car,
        "no_car_sections": no_car_sections,
        "no_car_sections_json": json.dumps(
            [{"id": sec["id"], "rows": sec["rows"]} for sec in no_car_sections]
        ),
        "opts": Item._meta,
        "display_currency": cc["display_currency"],
        "usdt_rate": cc["usdt_rate"],
        "currency_label": cc["currency_label"],
        "toggle_url": cc["toggle_url"],
        "toggle_label": cc["toggle_label"],
    }
    return render(request, "admin/finance/item/sum_last_prices.html", context)


@staff_member_required
def test_prices_view(request):
    """Admin view: fetch and display current price per type and final price (price × factor × stock) for your items."""
    cc = _currency_context(request)
    to_display = cc["to_display"]

    type_results = []
    for choice_value, choice_label in ItemType.choices:
        price = get_current_price(ItemType(choice_value))
        type_results.append({
            "type_value": choice_value,
            "type_label": choice_label,
            "price": price,
            "display_price": to_display(price) if price is not None else None,
        })
    # Current user's items with final price = fetched price × factor × stock; update item.last_price when we have a result
    user_items = Item.objects.filter(user=request.user).select_related("user").order_by("name")
    items_with_final_price = []
    for item in user_items:
        final = get_final_price(item)
        if final is not None:
            item.last_price = final
            item.save(update_fields=["last_price"])
        items_with_final_price.append({
            "item": item,
            "final_price": final,
            "display_final_price": to_display(final) if final is not None else None,
        })
    total_toman = sum(
        e["final_price"] for e in items_with_final_price if e["final_price"] is not None
    )
    total_value = to_display(total_toman)

    # Record price history: one row per item per day (today's value)
    today = timezone.now().date()
    for entry in items_with_final_price:
        if entry["final_price"] is not None:
            item = entry["item"]
            if not PriceHistory.objects.filter(date=today, item=item).exists():
                PriceHistory.objects.create(date=today, item=item, price=entry["final_price"])

    context = {
        "title": "Update all prices",
        "results": type_results,
        "items_with_final_price": items_with_final_price,
        "total_value": total_value,
        "opts": Item._meta,
        "display_currency": cc["display_currency"],
        "usdt_rate": cc["usdt_rate"],
        "currency_label": cc["currency_label"],
        "toggle_url": cc["toggle_url"],
        "toggle_label": cc["toggle_label"],
    }
    return render(request, "admin/finance/item/test_prices.html", context)


@staff_member_required
def sum_selected_view(request):
    """Admin view: sum last_price for selected item IDs (GET param ids=1,2,3)."""
    cc = _currency_context(request)
    to_display = cc["to_display"]

    ids_param = request.GET.get("ids", "").strip()
    if not ids_param:
        context = {
            "title": "Sum selected items",
            "items_display": [],
            "total_value": 0,
            "opts": Item._meta,
            "error": "No items selected. Select items and use the action “Sum selected items”.",
            "display_currency": cc["display_currency"],
            "usdt_rate": cc["usdt_rate"],
            "currency_label": cc["currency_label"],
            "toggle_url": cc["toggle_url"],
            "toggle_label": cc["toggle_label"],
        }
        return render(request, "admin/finance/item/sum_selected.html", context)
    try:
        ids = [int(x) for x in ids_param.split(",") if x.strip()]
    except ValueError:
        context = {
            "title": "Sum selected items",
            "items_display": [],
            "total_value": 0,
            "opts": Item._meta,
            "error": "Invalid IDs.",
            "display_currency": cc["display_currency"],
            "usdt_rate": cc["usdt_rate"],
            "currency_label": cc["currency_label"],
            "toggle_url": cc["toggle_url"],
            "toggle_label": cc["toggle_label"],
        }
        return render(request, "admin/finance/item/sum_selected.html", context)
    items = (
        Item.objects.filter(user=request.user, pk__in=ids)
        .exclude(last_price__isnull=True)
        .exclude(last_price=0)
        .order_by("name")
    )
    total = sum(item.last_price for item in items)
    items_display = []
    for item in items:
        dp = to_display(item.last_price)
        stock = item.stock if item.stock else 1
        factor = float(item.factor) if item.factor else 1
        base_price = dp / (stock * factor) if (stock * factor) else 0
        items_display.append((item, dp, stock, factor, base_price))
    context = {
        "title": "Sum selected items",
        "items_display": items_display,
        "total_value": to_display(total),
        "opts": Item._meta,
        "display_currency": cc["display_currency"],
        "usdt_rate": cc["usdt_rate"],
        "currency_label": cc["currency_label"],
        "toggle_url": cc["toggle_url"],
        "toggle_label": cc["toggle_label"],
    }
    return render(request, "admin/finance/item/sum_selected.html", context)


def _price_history_graph_data(request):
    """Build labels (dates) and datasets (one per item: label + data list) for price-over-time chart."""
    cc = _currency_context(request)
    to_display = cc["to_display"]

    user_items = Item.objects.filter(user=request.user).order_by("name")
    # All dates that have any price history for this user's items
    dates = list(
        PriceHistory.objects.filter(item__user=request.user)
        .values_list("date", flat=True)
        .distinct()
        .order_by("date")
    )
    # Per-item: map date -> price
    history_by_item = {}
    for item in user_items:
        history_by_item[item.id] = dict(
            PriceHistory.objects.filter(item=item).values_list("date", "price")
        )
    # Build Chart.js datasets: one line per item (values converted to display currency)
    colors = [
        "#4472C4", "#ED7D31", "#70AD47", "#FFC000", "#5B9BD5",
        "#264478", "#9E480E", "#636363", "#997300", "#C4A035",
    ]
    datasets = []
    for i, item in enumerate(user_items):
        by_date = history_by_item.get(item.id, {})
        # Use float for JSON; None for missing date so the line spans; convert to display currency
        data = [
            to_display(by_date[d]) if d in by_date else None
            for d in dates
        ]
        datasets.append({
            "label": item.name,
            "data": data,
            "borderColor": colors[i % len(colors)],
            "backgroundColor": "transparent",
            "tension": 0.2,
        })
    labels = [d.isoformat() for d in dates]
    return labels, datasets, cc


@staff_member_required
def save_current_prices_view(request):
    """Save current last_price of user's items to price history for today (one per item per day)."""
    today = timezone.now().date()
    items = Item.objects.filter(
        user=request.user
    ).exclude(last_price__isnull=True).exclude(last_price=0)
    saved = 0
    for item in items:
        if not PriceHistory.objects.filter(date=today, item=item).exists():
            PriceHistory.objects.create(date=today, item=item, price=item.last_price)
            saved += 1
    if saved:
        messages.success(request, f"Saved current prices for {saved} item(s) to history.")
    else:
        messages.info(request, "No new prices to save (all items already have a record for today or have no last_price).")
    return redirect(reverse("admin:finance_item_price_history_graph"))


@staff_member_required
def price_history_graph_view(request):
    """Admin view: line graph of each item's price (value) over time."""
    labels, datasets, cc = _price_history_graph_data(request)
    context = {
        "title": "Price history",
        "labels_json": json.dumps(labels),
        "datasets_json": json.dumps(datasets),
        "opts": Item._meta,
        "display_currency": cc["display_currency"],
        "usdt_rate": cc["usdt_rate"],
        "currency_label": cc["currency_label"],
        "toggle_url": cc["toggle_url"],
        "toggle_label": cc["toggle_label"],
    }
    return render(request, "admin/finance/item/price_history_graph.html", context)


CATEGORY_SLUGS = {cat: cat.lower().replace(" ", "-") for cat in CATEGORY_GROUPS}
SLUG_TO_CATEGORY = {slug: cat for cat, slug in CATEGORY_SLUGS.items()}
# {category label: [type value, ...]}
CATEGORY_TYPE_VALUES = {
    cat: [t.value for t in type_list] for cat, type_list in CATEGORY_GROUPS.items()
}


def _parse_pct(raw):
    """Parse a percentage input; return None for blank/invalid/zero-or-less."""
    if raw is None:
        return None
    raw = raw.strip().replace("%", "")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def _without_blocked(item):
    """An unsaved copy of ``item`` holding only its free part (blocked part removed)."""
    if item.free_fraction >= 1.0:
        return item
    free = copy.copy(item)
    free.last_price = Decimal(str(item.last_price)) * Decimal(str(item.free_fraction))
    free.factor = (item.factor or 0) - (item.blocked_factor or 0)
    free.stock = (item.stock or 0) - (item.blocked_stock or 0)
    free.blocked_factor = 0
    free.blocked_stock = 0
    return free


@staff_member_required
def rebalance_view(request):
    """
    Admin view: plan how to reach target percentages.

    Pick target percentages for item types and/or categories, and optionally
    pick items to sell as the funding source. The result says how much to buy
    of what, and how much to sell of what (or how much new money to add when
    no source is selected).
    """
    cc = _currency_context(request)
    to_display = cc["to_display"]

    all_items = list(Item.objects.filter(user=request.user).order_by("name"))
    priced_items = [i for i in all_items if i.last_price]

    # The whole form state lives in the query string on GET, so a plan is
    # bookmarkable and toggling exclusions or currency keeps it. POST works too.
    data = request.POST if request.method == "POST" else request.GET

    def _id_list(name):
        """IDs from repeated params (?x=1&x=2) or comma-separated (?x=1,2)."""
        found = set()
        for raw in data.getlist(name):
            for part in str(raw).split(","):
                part = part.strip()
                if not part:
                    continue
                try:
                    found.add(int(part))
                except ValueError:
                    continue
        return found

    entered_types = {}
    entered_categories = {}
    excluded_ids = _id_list("exclude")
    selected_source_ids = _id_list("sources")
    transform = data.get("transform") in ("1", "on", "true")
    exclude_blocked = data.get("exclude_blocked") in ("1", "on", "true")

    submitted = request.method == "POST" or bool(
        excluded_ids
        or selected_source_ids
        or transform
        or exclude_blocked
        or any(k.startswith(("target_type_", "target_cat_")) for k in request.GET)
    )

    for choice_value, _ in ItemType.choices:
        pct = _parse_pct(data.get(f"target_type_{choice_value}"))
        if pct is not None:
            entered_types[choice_value] = pct
    for cat, slug in CATEGORY_SLUGS.items():
        pct = _parse_pct(data.get(f"target_cat_{slug}"))
        if pct is not None:
            entered_categories[cat] = pct

    # Excluded items are out of the portfolio entirely: out of the total, out of
    # every percentage, and not available as a funding source.
    active_items = [i for i in priced_items if i.pk not in excluded_ids]
    # Blocked value per category among the (non-excluded) items, so the result can
    # also be shown with it added back.
    blocked_by_cat = {}
    for i in active_items:
        if i.free_fraction < 1.0:
            cat = TYPE_TO_CATEGORY.get(i.type) or _type_display_name(i.type)
            blocked_by_cat[cat] = blocked_by_cat.get(cat, 0.0) + i.blocked_value
    if exclude_blocked:
        # Leave the blocked part of each item out of the total and every percentage,
        # as if you only held the free part. Copies, so nothing is saved.
        active_items = [_without_blocked(i) for i in active_items]
        active_items = [i for i in active_items if i.last_price]
    excluded_items = [i for i in priced_items if i.pk in excluded_ids]
    total = sum(float(i.last_price) for i in active_items)
    excluded_total = sum(float(i.last_price) for i in excluded_items)

    value_by_type = {}
    for item in active_items:
        value_by_type[item.type] = value_by_type.get(item.type, 0.0) + float(item.last_price)

    # Form rows: every type you actually hold, plus every type with a target set
    type_rows = []
    for choice_value, choice_label in ItemType.choices:
        current = value_by_type.get(choice_value, 0.0)
        if current <= 0 and choice_value not in entered_types:
            continue
        type_rows.append({
            "key": choice_value,
            "label": choice_label,
            "field": f"target_type_{choice_value}",
            "current_value": to_display(current),
            "current_pct": round(current / total * 100, 2) if total else 0,
            "entered": entered_types.get(choice_value, ""),
        })

    category_rows = []
    for cat in CATEGORY_ORDER:
        if cat not in CATEGORY_TYPE_VALUES:
            continue
        current = sum(value_by_type.get(t, 0.0) for t in CATEGORY_TYPE_VALUES[cat])
        category_rows.append({
            "key": cat,
            "label": cat,
            "field": f"target_cat_{CATEGORY_SLUGS[cat]}",
            "current_value": to_display(current),
            "current_pct": round(current / total * 100, 2) if total else 0,
            "entered": entered_categories.get(cat, ""),
        })

    source_rows = []
    for item in priced_items:
        source_rows.append({
            "item": item,
            "type_label": item.get_type_display(),
            "value": to_display(float(item.last_price)),
            "blocked": to_display(item.blocked_value) if item.free_fraction < 1.0 else None,
            "checked": item.pk in selected_source_ids and item.pk not in excluded_ids,
            "excluded": item.pk in excluded_ids,
        })

    context = {
        "title": "Rebalance planner",
        "opts": Item._meta,
        "type_rows": type_rows,
        "category_rows": category_rows,
        "source_rows": source_rows,
        "total_value": to_display(total),
        "excluded_total": to_display(excluded_total),
        "excluded_count": len(excluded_items),
        "excluded_names": ", ".join(i.name for i in excluded_items),
        "submitted": submitted,
        "transform": transform,
        "exclude_blocked": exclude_blocked,
        "saved_plans": SavedPlan.objects.filter(user=request.user),
        "plan_query": _plan_query(request.GET),
        "current_plan": SavedPlan.objects.filter(
            user=request.user, pk=request.GET.get("plan") or 0
        ).first() if (request.GET.get("plan") or "").isdigit() else None,
        "has_blocked": any(i.free_fraction < 1.0 for i in priced_items),
        "display_currency": cc["display_currency"],
        "usdt_rate": cc["usdt_rate"],
        "currency_label": cc["currency_label"],
        "toggle_url": cc["toggle_url"],
        "toggle_label": cc["toggle_label"],
    }

    if not submitted:
        return render(request, "admin/finance/item/rebalance.html", context)

    targets = (
        [{"basis": "type", "key": k, "target_pct": v} for k, v in entered_types.items()]
        + [{"basis": "category", "key": k, "target_pct": v} for k, v in entered_categories.items()]
    )
    if not active_items:
        context["errors"] = [
            "You excluded every item, so there's no portfolio left to rebalance."
            if excluded_items else
            "None of your items have a value yet. Recalculate item prices first."
        ]
        return render(request, "admin/finance/item/rebalance.html", context)

    if not targets:
        # Running with nothing targeted is legitimate: it just reports the
        # current allocation (with any exclusions applied) and plans nothing.
        context["show_current_only"] = True
        return render(request, "admin/finance/item/rebalance.html", context)

    source_items = [i for i in active_items if i.pk in selected_source_ids]

    plan = build_rebalance_plan(
        items=active_items,
        targets=targets,
        source_items=source_items,
        type_to_category=TYPE_TO_CATEGORY,
        category_types=CATEGORY_TYPE_VALUES,
        type_label=_type_display_name,
        transform=transform,
        spare_category=TYPE_TO_CATEGORY.get(ItemType.Toman.value),
    )

    context["errors"] = plan.errors
    context["warnings"] = plan.warnings
    context["plan_mode"] = plan.mode
    context["total_before"] = to_display(plan.total_before)
    context["total_after"] = to_display(plan.total_after)
    context["money_needed"] = to_display(plan.money_needed)
    context["total_to_move"] = to_display(plan.total_to_move)
    context["spare_money"] = to_display(plan.spare_money)
    context["total_sold"] = to_display(sum(s.sell_value for s in plan.sources))
    context["has_spare"] = plan.spare_money > 0.005
    context["spare_category"] = TYPE_TO_CATEGORY.get(ItemType.Toman.value)
    context["plan_targets"] = [
        {
            "label": t.label,
            "basis": t.basis,
            "current_pct": round(t.current_pct, 2),
            "target_pct": t.target_pct,
            "current_value": to_display(t.current_value),
            "target_value": to_display(t.target_value),
            "buy_value": to_display(t.buy_value),
            "buy_units": t.buy_units,
            "unit_price": to_display(t.unit_price) if t.unit_price else None,
            "over_target": t.over_target,
            "sold_value": to_display(t.sold_from_group),
            "candidates": [
                {
                    "label": c["label"],
                    "unit_price": to_display(c["unit_price"]),
                    "units": c["units"],
                }
                for c in t.candidates
            ],
        }
        for t in plan.targets
    ]
    context["plan_sources"] = [
        {
            "name": s.item.name,
            "type_label": s.item.get_type_display(),
            "current_value": to_display(s.current_value),
            "sell_value": to_display(s.sell_value),
            "sell_units": s.sell_units,
            "stock": s.item.stock,
            "remaining_value": to_display(s.remaining_value),
            "inside_target": s.inside_target,
        }
        for s in plan.sources
    ]
    def _after_table(title, hint, rows, total_before, total_after):
        return {
            "title": title,
            "hint": hint,
            "total_before": to_display(total_before),
            "total_after": to_display(total_after),
            "rows": [
                {
                    "label": label,
                    "before_value": to_display(b),
                    "after_value": to_display(a),
                    "before_pct": round(b / total_before * 100, 2) if total_before else 0,
                    "after_pct": round(a / total_after * 100, 2) if total_after else 0,
                    "delta_pct": round(
                        (a / total_after if total_after else 0) * 100
                        - (b / total_before if total_before else 0) * 100, 2
                    ),
                    "targeted": targeted,
                }
                for label, b, a, targeted in rows
            ],
        }

    base_rows = [(r.label, r.before_value, r.after_value, r.targeted) for r in plan.after]
    after_tables = [
        _after_table(
            "After the plan" + (" (blocked excluded)" if exclude_blocked else ""),
            "Every category's share once all the sells and buys above are done.",
            base_rows, plan.total_before, plan.total_after,
        )
    ]
    blocked_total = sum(blocked_by_cat.values())
    if exclude_blocked and blocked_total > 0.005 and plan.after:
        # Same result with the blocked part added back (it is never sold, so it's
        # the same on both sides). Manually excluded items stay out.
        rows = [(l, b + blocked_by_cat.get(l, 0.0), a + blocked_by_cat.get(l, 0.0), t)
                for l, b, a, t in base_rows]
        seen = {r[0] for r in rows}
        rows += [(c, v, v, False) for c, v in blocked_by_cat.items() if c not in seen]
        rank = {c: n for n, c in enumerate(CATEGORY_ORDER)}
        rows.sort(key=lambda r: rank.get(r[0], len(rank)))
        after_tables.append(_after_table(
            "After the plan (blocked included)",
            "The same plan with the blocked part of every item counted again. "
            "Items you excluded by hand stay out.",
            rows, plan.total_before + blocked_total, plan.total_after + blocked_total,
        ))
    context["after_tables"] = after_tables
    context["has_plan"] = plan.ok
    return render(request, "admin/finance/item/rebalance.html", context)


def _plan_query(params):
    """The query string that defines a plan -- everything but which saved plan is open."""
    params = params.copy()
    params.pop("plan", None)
    return params.urlencode()


@staff_member_required
def save_plan_view(request):
    """POST: save the current rebalance query string under a name."""
    if request.method != "POST":
        return redirect(reverse("admin:finance_item_rebalance"))
    query = request.POST.get("query", "")
    name = (request.POST.get("name") or "").strip()
    existing = None
    if request.POST.get("update") and (request.POST.get("plan") or "").isdigit():
        existing = SavedPlan.objects.filter(user=request.user, pk=request.POST["plan"]).first()
    if existing:
        # Overwrite the plan you opened instead of creating another one.
        existing.query = query
        if name:
            existing.name = name
        existing.save()
        plan = existing
        messages.success(request, f"Updated plan “{plan.name}”.")
    else:
        name = name or timezone.now().strftime("Plan %Y-%m-%d %H:%M")
        plan = SavedPlan.objects.create(user=request.user, name=name, query=query)
        messages.success(request, f"Saved plan “{name}”.")
    return redirect(
        reverse("admin:finance_item_rebalance") + "?" + (query + "&" if query else "")
        + f"plan={plan.pk}"
    )


@staff_member_required
def delete_plan_view(request, pk):
    """POST: delete one of your saved plans."""
    plan = get_object_or_404(SavedPlan, pk=pk, user=request.user)
    if request.method == "POST":
        plan.delete()
        messages.success(request, f"Deleted plan “{plan.name}”.")
    return redirect(reverse("admin:finance_item_rebalance"))


@staff_member_required
def save_total_view(request):
    """Save the current portfolio total (Toman, and USDT at today's rate) as a TotalSnapshot."""
    if request.method == "POST":
        user_items = Item.objects.filter(user=request.user)
        total = user_items.aggregate(t=Sum("last_price"))["t"] or 0
        rate = UsdtTomanRate.get_latest_rate()
        total_usdt = (Decimal(total) / rate) if rate else None
        breakdown = [
            {
                "id": it.pk, "name": it.name, "type": it.type,
                "factor": str(it.factor), "stock": str(it.stock),
                "value": float(it.last_price or 0),
                "value_usdt": (float(it.last_price or 0) / float(rate)) if rate else None,
            }
            for it in user_items
        ]
        TotalSnapshot.objects.create(
            user=request.user, total_toman=total, usdt_rate=rate, total_usdt=total_usdt,
            items=breakdown,
        )
        msg = f"Saved total: {_format_currency(total, 0)} Toman"
        if total_usdt is not None:
            msg += f" = {_format_currency(total_usdt, 2)} USDT (1 USDT = {_format_currency(rate, 0)} Toman)"
        else:
            msg += " (no USDT rate yet, so no USDT value)"
        messages.success(request, msg + ".")
    next_url = request.POST.get("next") or request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect(reverse("admin:finance_totalsnapshot_changelist"))


def _safe_next(request, default):
    next_url = request.POST.get("next") or request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return next_url
    return default


def _sync_remote_label(remote):
    who = remote.get("device") or "unknown device"
    when = remote.get("pushed_at") or "unknown time"
    return f"{who}, {when}"


@staff_member_required
def sync_view(request):
    """POST: one smart sync with Workers KV (push, pull, or stop at a conflict for the user to pick)."""
    back = _safe_next(request, reverse("admin:finance_item_changelist"))
    if request.method != "POST":
        return redirect(back)
    if not db_sync.is_configured():
        messages.info(request, "Set up sync first.")
        return redirect(reverse("admin:finance_item_sync_settings") + "?" + urlencode({"next": back}))
    force = request.POST.get("force")
    user_pk = request.user.pk
    try:
        result = db_sync.sync(force=force if force in ("push", "pull") else None)
    except db_sync.SyncError as exc:
        messages.error(request, f"Sync failed: {exc}")
        return redirect(back)

    action = result["action"]
    if action == "conflict":
        context = {
            "title": "Sync conflict",
            "opts": Item._meta,
            "remote_label": _sync_remote_label(result["remote"]),
            "last_sync": result["last_sync"],
            "next": back,
        }
        return render(request, "admin/finance/item/sync_conflict.html", context)
    if action == "pulled":
        # The pulled database has its own sessions table; log the same user back in so the
        # desktop server doesn't bounce to the login page.
        from django.contrib.auth import get_user_model, login

        user = get_user_model().objects.filter(pk=user_pk).first()
        if user is not None:
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(
            request,
            f"Pulled the cloud copy ({_sync_remote_label(result['remote'])}). "
            "The previous local database was backed up first.",
        )
    elif action == "pushed":
        messages.success(request, f"Pushed this database to the cloud ({result['size'] / 1024:,.0f} KB).")
    else:
        messages.success(request, "Already in sync.")
    return redirect(back)


@staff_member_required
def sync_settings_view(request):
    """Cloudflare KV credentials and this device's name, stored in DATA_DIR/sync.json (not the DB)."""
    config = db_sync.load_config()
    if request.method == "POST" and request.POST.get("connect"):
        try:
            config = db_sync.connect_with_token(
                request.POST.get("token", ""), (request.POST.get("device_name") or "").strip()
            )
        except db_sync.SyncError as exc:
            messages.error(request, f"Couldn't connect: {exc}")
            return redirect(request.get_full_path())
        where = config.get("account_name") or config["account_id"]
        messages.success(request, f"Connected to Cloudflare ({where}, KV namespace “{db_sync.DEFAULT_NAMESPACE}”). Sync is ready.")
        return redirect(_safe_next(request, reverse("admin:finance_item_changelist")))
    if request.method == "POST":
        for field in db_sync.CONFIG_FIELDS:
            value = (request.POST.get(field) or "").strip()
            # A blank secret means "keep the stored one", so it never has to be shown.
            if field == db_sync.SECRET_FIELD and not value:
                continue
            config[field] = value
        if request.POST.get("reset_state"):
            config.pop("state", None)
        db_sync.save_config(config)
        messages.success(request, "Sync settings saved.")
        return redirect(_safe_next(request, reverse("admin:finance_item_changelist")))
    form = {f: config.get(f, "") for f in db_sync.CONFIG_FIELDS if f != db_sync.SECRET_FIELD}
    form.setdefault("object_key", "")
    context = {
        "title": "Sync settings",
        "opts": Item._meta,
        "form": form,
        "has_secret": bool(config.get(db_sync.SECRET_FIELD)),
        "connected": db_sync.is_configured(config),
        "account_name": config.get("account_name", ""),
        "token_url": db_sync.TOKEN_TEMPLATE_URL,
        "state": config.get("state"),
        "next": request.GET.get("next", ""),
    }
    return render(request, "admin/finance/item/sync_settings.html", context)


def _snapshot_diff(old, new):
    """
    Compare two TotalSnapshots (``old`` earlier). Items are matched by id (falling back to
    name), so renames still line up. Values are Toman. Returns item rows (only those that
    changed), category rows, and whether both sides carry a per-item breakdown.
    """
    def keyed(snap):
        return {(r.get("id") or r.get("name")): r for r in (snap.items or [])}

    def qty(r):
        def trim(x):
            try:
                return f"{Decimal(str(x)).normalize():f}"
            except (InvalidOperation, ValueError):
                return str(x)
        return f"{trim(r.get('stock'))} × {trim(r.get('factor'))}" if r else ""

    def usdt(r, snap):
        if r.get("value_usdt") is not None:
            return float(r["value_usdt"])
        return float(r["value"]) / float(snap.usdt_rate) if snap.usdt_rate else None

    a, b = keyed(old), keyed(new)
    rows = []
    for key in list(a) + [k for k in b if k not in a]:
        ra, rb = a.get(key), b.get(key)
        va = float(ra["value"]) if ra else 0.0
        vb = float(rb["value"]) if rb else 0.0
        # USDT at each snapshot's own rate; older rows without it fall back to that rate.
        ua = usdt(ra, old) if ra else 0.0
        ub = usdt(rb, new) if rb else 0.0
        ref = rb or ra
        status = "added" if not ra else "removed" if not rb else "changed"
        qty_changed = bool(ra and rb and (ra.get("factor") != rb.get("factor") or ra.get("stock") != rb.get("stock")))
        if status == "changed" and abs(vb - va) < 0.5 and not qty_changed:
            continue
        rows.append({
            "name": ref.get("name"),
            "type_label": _type_display_name(ref.get("type")),
            "status": status,
            "before": va, "after": vb, "delta": vb - va,
            "delta_pct": ((vb - va) / va * 100) if va else None,
            "before_usdt": ua, "after_usdt": ub,
            "delta_usdt": (ub - ua) if ua is not None and ub is not None else None,
            "qty_changed": qty_changed,
            "before_qty": qty(ra),
            "after_qty": qty(rb),
        })
    rows.sort(key=lambda r: -abs(r["delta"]))

    cats = {}
    for side, data in (("before", a), ("after", b)):
        for r in data.values():
            cat = TYPE_TO_CATEGORY.get(r.get("type")) or _type_display_name(r.get("type"))
            c = cats.setdefault(cat, {"label": cat, "before": 0.0, "after": 0.0,
                                      "before_usdt": 0.0, "after_usdt": 0.0})
            c[side] += float(r["value"])
            u = usdt(r, old if side == "before" else new)
            c[side + "_usdt"] = None if u is None or c[side + "_usdt"] is None else c[side + "_usdt"] + u
    order = CATEGORY_ORDER + sorted(c for c in cats if c not in CATEGORY_ORDER)
    cat_rows = []
    for cat in order:
        if cat in cats:
            c = cats[cat]
            c["delta"] = c["after"] - c["before"]
            c["delta_pct"] = (c["delta"] / c["before"] * 100) if c["before"] else None
            c["delta_usdt"] = (c["after_usdt"] - c["before_usdt"]) if None not in (c["before_usdt"], c["after_usdt"]) else None
            cat_rows.append(c)
    return rows, cat_rows, bool(a and b)


@staff_member_required
def snapshot_compare_view(request):
    """Side-by-side of two TotalSnapshots: totals, rate, and what changed per item/category."""
    ids = [i for i in request.GET.get("ids", "").split(",") if i.isdigit()]
    snaps = list(TotalSnapshot.objects.filter(user=request.user, pk__in=ids).order_by("created_at"))
    if len(snaps) != 2:
        messages.error(request, "Pick exactly two snapshots to compare.")
        return redirect(reverse("admin:finance_totalsnapshot_changelist"))
    old, new = snaps
    rows, cat_rows, has_breakdown = _snapshot_diff(old, new)

    def delta(x, y):
        if x is None or y is None:
            return None
        x, y = float(x), float(y)
        return {"abs": y - x, "pct": ((y - x) / x * 100) if x else None}

    return render(request, "admin/finance/totalsnapshot/compare.html", {
        **admin.site.each_context(request),
        "title": "Compare snapshots",
        "old": old, "new": new,
        "toman_delta": delta(old.total_toman, new.total_toman),
        "usdt_delta": delta(old.total_usdt, new.total_usdt),
        "rate_delta": delta(old.usdt_rate, new.usdt_rate),
        "rows": rows, "cat_rows": cat_rows, "has_breakdown": has_breakdown,
        "cat_total_before": sum(c["before"] for c in cat_rows),
        "cat_total_after": sum(c["after"] for c in cat_rows),
    })


@admin.register(UsdtTomanRate)
class UsdtTomanRateAdmin(admin.ModelAdmin):
    list_display = ("rate", "updated_at")
    ordering = ("-updated_at",)
    readonly_fields = ("updated_at",)

    def has_add_permission(self, request):
        return True

    def has_delete_permission(self, request, obj=None):
        return True


@admin.register(PriceHistory)
class PriceHistoryAdmin(admin.ModelAdmin):
    list_display = ("date", "item", "formatted_price")

    @admin.display(description="Price")
    def formatted_price(self, obj):
        return _format_currency(obj.price)
    list_filter = ("date",)
    ordering = ("-date", "item__name")
    date_hierarchy = "date"
    raw_id_fields = ("item",)


def _format_currency(value, decimal_places=2):
    """Format a number as currency (thousands separators, decimal places)."""
    if value is None:
        return "-"
    try:
        n = float(value)
    except (TypeError, ValueError):
        return "-"
    return f"{n:,.{decimal_places}f}"


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = (
        "name", "type", "factor", "stock", "formatted_last_price", "formatted_blocked",
        "user", "description",
    )
    list_filter = ("type", "user")
    search_fields = ("name", "description")
    raw_id_fields = ("user",)
    fieldsets = (
        (None, {"fields": (
            "name", "description", "type", "user", "last_price", "factor", "stock",
            "blocked_factor", "blocked_stock",
        )}),
        ("Car (bama price minus mileage)", {
            "classes": ("collapse",),
            "description": "% off zero-km price = min(base + per 1,000 km × km / 1000, max); none at 0 km.",
            "fields": ("mileage_km", "used_base_drop_pct", "used_drop_per_1000km_pct", "used_max_drop_pct"),
        }),
    )

    actions = ["recalculate_last_price", "sum_selected_items", "rebalance_from_selected", "export_selected_json"]

    def changelist_view(self, request, extra_context=None):
        response = super().changelist_view(request, extra_context)
        # Summary strip above the list: totals for whatever the filters currently show.
        cl = getattr(response, "context_data", {}).get("cl") if hasattr(response, "context_data") else None
        if cl is not None:
            qs = cl.queryset
            response.context_data["summary"] = {
                "total": qs.aggregate(t=Sum("last_price"))["t"] or 0,
                "count": qs.count(),
                "usdt_rate": UsdtTomanRate.get_latest_rate(),
            }
        return response

    @admin.display(description="Last price")
    def formatted_last_price(self, obj):
        return _format_currency(obj.last_price)

    @admin.display(description="Blocked")
    def formatted_blocked(self, obj):
        if obj.free_fraction >= 1.0:
            return "-"
        return f"{_format_currency(obj.blocked_value)} ({(1 - obj.free_fraction) * 100:.1f}%)"

    def get_urls(self):
        urls = super().get_urls()
        extra = [
            path("test-prices/", self.admin_site.admin_view(test_prices_view), name="finance_item_testprices"),
            path("sum-last-prices/", self.admin_site.admin_view(sum_last_prices_view), name="finance_item_sumlastprices"),
            path("sum-selected/", self.admin_site.admin_view(sum_selected_view), name="finance_item_sumselected"),
            path("price-history-graph/", self.admin_site.admin_view(price_history_graph_view), name="finance_item_price_history_graph"),
            path("save-current-prices/", self.admin_site.admin_view(save_current_prices_view), name="finance_item_save_current_prices"),
            path("update-usdt-price/", self.admin_site.admin_view(update_usdt_price_view), name="finance_item_update_usdt_price"),
            path("export-json/", self.admin_site.admin_view(export_json_view), name="finance_item_export_json"),
            path("export-json-options/", self.admin_site.admin_view(export_json_options_view), name="finance_item_export_json_options"),
            path("import-json/", self.admin_site.admin_view(import_json_view), name="finance_item_import_json"),
            path("rebalance/", self.admin_site.admin_view(rebalance_view), name="finance_item_rebalance"),
            path("rebalance/save/", self.admin_site.admin_view(save_plan_view), name="finance_item_rebalance_save"),
            path("rebalance/plans/<int:pk>/delete/", self.admin_site.admin_view(delete_plan_view), name="finance_item_rebalance_delete"),
            path("save-total/", self.admin_site.admin_view(save_total_view), name="finance_item_save_total"),
            path("sync/", self.admin_site.admin_view(sync_view), name="finance_item_sync"),
            path("sync/settings/", self.admin_site.admin_view(sync_settings_view), name="finance_item_sync_settings"),
        ]
        return extra + urls

    @admin.action(description="Recalculate last_price (selected items)")
    def recalculate_last_price(self, request, queryset):
        updated = 0
        for item in queryset:
            final = get_final_price(item)
            if final is not None:
                item.last_price = final
                item.save(update_fields=["last_price"])
                updated += 1
        self.message_user(request, f"Updated last_price for {updated} item(s).")

    @admin.action(description="Sum selected items")
    def sum_selected_items(self, request, queryset):
        ids = list(queryset.values_list("pk", flat=True))
        if not ids:
            self.message_user(request, "No items selected.", level=40)
            return
        url = reverse("admin:finance_item_sumselected") + "?" + urlencode({"ids": ",".join(map(str, ids))})
        return redirect(url)

    @admin.action(description="Rebalance: sell from selected items")
    def rebalance_from_selected(self, request, queryset):
        ids = list(queryset.values_list("pk", flat=True))
        if not ids:
            self.message_user(request, "No items selected.", level=40)
            return
        url = reverse("admin:finance_item_rebalance") + "?" + urlencode({"sources": ",".join(map(str, ids))})
        return redirect(url)

    @admin.action(description="Export selected as JSON")
    def export_selected_json(self, request, queryset):
        ids = list(queryset.values_list("pk", flat=True))
        if not ids:
            self.message_user(request, "No items selected.", level=40)
            return
        # Download immediately with default options (history=1, usdt_rates=0)
        q = urlencode({"ids": ",".join(map(str, ids)), "history": "1", "usdt_rates": "0"})
        return redirect(reverse("admin:finance_item_export_json") + "?" + q)


@admin.register(TotalSnapshot)
class TotalSnapshotAdmin(admin.ModelAdmin):
    list_display = ("created_at", "formatted_toman", "formatted_usdt", "formatted_rate", "item_count")
    date_hierarchy = "created_at"
    actions = ["compare_selected"]

    def get_urls(self):
        return [
            path("compare/", self.admin_site.admin_view(snapshot_compare_view),
                 name="finance_totalsnapshot_compare"),
        ] + super().get_urls()

    @admin.action(description="Compare the two selected snapshots")
    def compare_selected(self, request, queryset):
        ids = list(queryset.values_list("pk", flat=True))
        if len(ids) != 2:
            self.message_user(request, "Select exactly two snapshots to compare.", messages.WARNING)
            return None
        return redirect(reverse("admin:finance_totalsnapshot_compare") + "?ids=" + ",".join(map(str, ids)))

    @admin.display(description="Items")
    def item_count(self, obj):
        return len(obj.items) if obj.items else "—"

    def get_queryset(self, request):
        return super().get_queryset(request).filter(user=request.user)

    def has_add_permission(self, request):
        return False  # rows come from the "Save total" button only

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="Total (Toman)", ordering="total_toman")
    def formatted_toman(self, obj):
        return _format_currency(obj.total_toman, 0)

    @admin.display(description="Total (USDT)", ordering="total_usdt")
    def formatted_usdt(self, obj):
        return _format_currency(obj.total_usdt, 2)

    @admin.display(description="1 USDT (Toman)")
    def formatted_rate(self, obj):
        return _format_currency(obj.usdt_rate, 0)


@admin.register(SavedPlan)
class SavedPlanAdmin(admin.ModelAdmin):
    list_display = ("name", "created_at")

    def get_queryset(self, request):
        return super().get_queryset(request).filter(user=request.user)
