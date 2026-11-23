from decimal import Decimal

from django.conf import settings
from django.db import models

from .enums import ItemType


class Item(models.Model):
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    last_price = models.DecimalField(max_digits=18, decimal_places=4, default=0, null=True, blank=True)
    factor = models.DecimalField(max_digits=18, decimal_places=10, default=1)
    stock = models.IntegerField(default=1, help_text="Count you have; final value = price × factor × stock")
    # Part of the holding that is locked and can't be sold (e.g. 100 of your USDT held
    # by an exchange). Either axis can be blocked; the free part is
    # (factor - blocked_factor) × (stock - blocked_stock).
    blocked_factor = models.DecimalField(
        max_digits=18, decimal_places=10, default=0,
        help_text="How much of the factor is blocked (e.g. 100 when factor is your USDT amount)",
    )
    blocked_stock = models.IntegerField(default=0, help_text="How many of the stock are blocked")
    # Cars only: km driven. The bama fetcher discounts the zero-km market price by it.
    mileage_km = models.PositiveIntegerField(
        default=0, help_text="Cars: kilometres driven (کارکرد); 0 = zero-km",
    )
    # Cars only: how mileage discounts the zero-km price. Percent off =
    # min(base + per_1000_km × km / 1000, max); nothing off at 0 km.
    used_base_drop_pct = models.DecimalField(
        max_digits=6, decimal_places=3, default=Decimal("2"),
        help_text="Cars: % off the zero-km price for no longer being zero (any km > 0)",
    )
    used_drop_per_1000km_pct = models.DecimalField(
        max_digits=6, decimal_places=3, default=Decimal("0.33"),
        help_text="Cars: extra % off per 1,000 km driven",
    )
    used_max_drop_pct = models.DecimalField(
        max_digits=6, decimal_places=3, default=Decimal("35"),
        help_text="Cars: cap on the total % off",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='items',
    )
    type = models.CharField(
        max_length=32,
        choices=ItemType.choices,
    )

    class Meta:
        db_table = 'finance_item'

    def __str__(self):
        return self.name

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.blocked_factor is not None and not 0 <= self.blocked_factor <= (self.factor or 0):
            errors["blocked_factor"] = "Must be between 0 and the factor."
        if self.blocked_stock is not None and not 0 <= self.blocked_stock <= (self.stock or 0):
            errors["blocked_stock"] = "Must be between 0 and the stock."
        if errors:
            raise ValidationError(errors)

    @property
    def free_fraction(self):
        """Share of the item's value that is not blocked, 0..1."""
        factor = float(self.factor or 0)
        stock = float(self.stock or 0)
        if factor <= 0 or stock <= 0:
            return 1.0
        free = (factor - float(self.blocked_factor or 0)) * (stock - float(self.blocked_stock or 0))
        return min(max(free / (factor * stock), 0.0), 1.0)

    @property
    def blocked_value(self):
        """Toman value of the blocked part, derived from last_price."""
        return float(self.last_price or 0) * (1.0 - self.free_fraction)


class UsdtTomanRate(models.Model):
    """
    Stored rate: 1 USDT = rate Toman. Used to convert Toman values to USDT in the UI.
    Update via "Update USDT price" (fetches live rate and saves here).
    """
    rate = models.DecimalField(max_digits=18, decimal_places=4)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "finance_usdt_toman_rate"
        ordering = ["-updated_at"]
        verbose_name = "USDT/Toman rate"
        verbose_name_plural = "USDT/Toman rates"

    def __str__(self):
        return f"1 USDT = {self.rate} Toman"

    @classmethod
    def get_latest_rate(cls):
        """Return the latest USDT/Toman rate (1 USDT = X Toman), or None if not set."""
        latest = cls.objects.order_by("-updated_at").first()
        return latest.rate if latest else None


class PriceHistory(models.Model):
    """
    One record per item per calendar day: the item's last_price (value) on that day.
    Used to graph price change over time.
    """
    date = models.DateField(db_index=True)
    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        related_name="price_history",
    )
    price = models.DecimalField(max_digits=18, decimal_places=4)

    class Meta:
        db_table = "finance_price_history"
        ordering = ["date"]
        verbose_name = "Price history"
        verbose_name_plural = "Price histories"
        constraints = [
            models.UniqueConstraint(fields=["date", "item"], name="finance_price_history_date_item_uniq"),
        ]

    def __str__(self):
        return f"{self.item.name} @ {self.date}: {self.price}"


class TotalSnapshot(models.Model):
    """
    The whole portfolio's value at one moment, saved by hand ("Save total"): the sum of
    every item's last_price in Toman, plus the USDT rate at that moment and the total in
    USDT at that rate. One row per save; never updated.
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="total_snapshots",
    )
    total_toman = models.DecimalField(max_digits=24, decimal_places=4)
    usdt_rate = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    total_usdt = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    # Per-item breakdown at save time, so two snapshots can be compared:
    # [{"id", "name", "type", "factor", "stock", "value", "value_usdt"}]: value in Toman,
    # value_usdt at that moment's rate (None if no rate yet).
    # Empty for snapshots saved before this was added.
    items = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "finance_total_snapshot"
        ordering = ["-created_at"]
        verbose_name = "Total snapshot"
        verbose_name_plural = "Total snapshots"

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M}: {self.total_toman} Toman"


class SavedPlan(models.Model):
    """A rebalance plan saved by name. The plan is its query string, re-run on open."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_plans",
    )
    name = models.CharField(max_length=255)
    query = models.TextField(help_text="Rebalance planner query string")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "finance_saved_plan"
        ordering = ["-created_at"]

    def __str__(self):
        return self.name
