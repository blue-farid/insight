from django import template

register = template.Library()


@register.filter
def currency(value, decimal_places=2):
    """Format a number as currency (thousands separators, optional decimal places)."""
    if value is None:
        return "—"
    try:
        n = float(value)
        dec = int(decimal_places)
    except (TypeError, ValueError):
        return "—"
    return f"{n:,.{dec}f}"
