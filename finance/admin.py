import json

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.http import urlencode

from .enums import ItemType
from .export_import import export_items_json, import_items_json
from .models import Item, PriceHistory, UsdtTomanRate
from .services import get_current_price, get_final_price


def _type_display_name(value):
    return next((label for v, label in ItemType.choices if v == value), value)


# Category groups for the "value by category" pie chart (Golds, Crypto, Not Rial Money, Cash, Others)
CATEGORY_GROUPS = {
    "Golds": [
        ItemType.GOLD_BAR_18, ItemType.GOLD_24K, ItemType.COIN_EMAMI, ItemType.COIN_ROB,
        ItemType.COIN_NIM, ItemType.COIN_BAHAR, ItemType.COIN_PRS100, ItemType.COIN_PRS400,
        ItemType.XAUT, ItemType.AYAR_FUND,
    ],
    "Crypto": [ItemType.BTC, ItemType.TON],
    "Not Rial Money": [ItemType.USDT],
    "Cash": [ItemType.Toman],
    "Others": [ItemType.SILVER, ItemType.UNKNOWN, ItemType.CAR],
}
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
    if not file:
        messages.error(request, "Please choose a JSON file to import.")
        context = {"title": "Import from JSON", "opts": Item._meta}
        return render(request, "admin/finance/item/import_json.html", context)

    try:
        data = json.load(file)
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
    return redirect(reverse("admin:finance_item_changelist"))


@staff_member_required
def sum_last_prices_view(request):
    """Admin view: sum all last_price values for current user's items (no fetching)."""
    cc = _currency_context(request)
    to_display = cc["to_display"]

    items = Item.objects.filter(user=request.user).exclude(last_price__isnull=True).exclude(last_price=0)
    total = sum(item.last_price for item in items)

    # Per-type breakdown for pie chart (value and percentage)
    type_totals = (
        Item.objects.filter(user=request.user)
        .exclude(last_price__isnull=True)
        .exclude(last_price=0)
        .values("type")
        .annotate(type_sum=Sum("last_price"))
        .order_by("-type_sum")
    )
    type_breakdown = []
    for row in type_totals:
        type_sum = float(row["type_sum"])
        pct = (type_sum / float(total) * 100) if total else 0
        type_breakdown.append({
            "label": _type_display_name(row["type"]),
            "value": to_display(type_sum),
            "percentage": round(pct, 1),
        })

    # Category breakdown (Golds, Crypto, Not Rial Money, Cash, Others) for second pie chart
    category_sums = {}
    for row in type_totals:
        cat = TYPE_TO_CATEGORY.get(row["type"], "Others")
        category_sums[cat] = category_sums.get(cat, 0) + float(row["type_sum"])
    category_order = ["Golds", "Crypto", "Not Rial Money", "Cash", "Others"]
    category_breakdown = []
    for cat in category_order:
        if cat in category_sums and category_sums[cat] > 0:
            s = category_sums[cat]
            pct = (s / float(total) * 100) if total else 0
            category_breakdown.append({
                "label": cat,
                "value": to_display(s),
                "percentage": round(pct, 1),
            })
    # Include any category not in order (e.g. if TYPE_TO_CATEGORY missed one)
    for cat, s in category_sums.items():
        if cat not in category_order or s == 0:
            continue
        if not any(b["label"] == cat for b in category_breakdown):
            pct = (s / float(total) * 100) if total else 0
            category_breakdown.append({"label": cat, "value": to_display(s), "percentage": round(pct, 1)})

    # Category breakdown excluding Car (same groups; total and Others exclude Car)
    type_totals_list = list(type_totals)
    car_sum = sum(float(r["type_sum"]) for r in type_totals_list if r["type"] == ItemType.CAR.value)
    total_no_car = float(total) - car_sum
    category_sums_no_car = {}
    for row in type_totals_list:
        if row["type"] == ItemType.CAR.value:
            continue
        cat = TYPE_TO_CATEGORY.get(row["type"], "Others")
        category_sums_no_car[cat] = category_sums_no_car.get(cat, 0) + float(row["type_sum"])
    category_breakdown_no_car = []
    for cat in category_order:
        if cat in category_sums_no_car and category_sums_no_car[cat] > 0:
            s = category_sums_no_car[cat]
            pct = (s / float(total_no_car) * 100) if total_no_car else 0
            category_breakdown_no_car.append({
                "label": cat,
                "value": to_display(s),
                "percentage": round(pct, 1),
            })

    items_display = [(item, to_display(item.last_price)) for item in items]
    context = {
        "title": "Sum last prices",
        "items_display": items_display,
        "total_value": to_display(total),
        "type_breakdown": type_breakdown,
        "type_breakdown_json": json.dumps(type_breakdown),
        "category_breakdown": category_breakdown,
        "category_breakdown_json": json.dumps(category_breakdown),
        "category_breakdown_no_car": category_breakdown_no_car,
        "category_breakdown_no_car_json": json.dumps(category_breakdown_no_car),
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
        "title": "Test prices",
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
    items_display = [(item, to_display(item.last_price)) for item in items]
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
    list_display = ("name", "type", "factor", "stock", "formatted_last_price", "user", "description")
    list_filter = ("type", "user")
    search_fields = ("name", "description")
    raw_id_fields = ("user",)

    actions = ["recalculate_last_price", "sum_selected_items", "export_selected_json"]

    @admin.display(description="Last price")
    def formatted_last_price(self, obj):
        return _format_currency(obj.last_price)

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

    @admin.action(description="Export selected as JSON")
    def export_selected_json(self, request, queryset):
        ids = list(queryset.values_list("pk", flat=True))
        if not ids:
            self.message_user(request, "No items selected.", level=40)
            return
        # Download immediately with default options (history=1, usdt_rates=0)
        q = urlencode({"ids": ",".join(map(str, ids)), "history": "1", "usdt_rates": "0"})
        return redirect(reverse("admin:finance_item_export_json") + "?" + q)
