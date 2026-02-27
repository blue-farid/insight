from django.conf import settings
from django.db import models

from .enums import ItemType


class Item(models.Model):
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    last_price = models.DecimalField(max_digits=18, decimal_places=4, default=0, null=True, blank=True)
    factor = models.DecimalField(max_digits=18, decimal_places=10, default=1)
    stock = models.IntegerField(default=1, help_text="Count you have; final value = price × factor × stock")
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
