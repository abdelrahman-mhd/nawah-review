"""Template helpers.

Provenance: original code. Arabic UI keeps Latin digits and a dot decimal
separator, the convention Egyptian accountants and the ETA portal use.
"""
from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def money(value, places=2):
    """Format a number as 18,500.00 — Latin digits, dot decimal, thousand separators."""
    if value is None or value == "":
        return "—"
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return value
    return f"{amount:,.{int(places)}f}"


VOUCHER_LABELS = {
    "Journal Entry": "قيد يومية",
    "Sales Invoice": "فاتورة بيع",
    "Purchase Invoice": "فاتورة شراء",
    "Payment Entry": "سند دفع",
    "Period Closing Voucher": "قيد إقفال الفترة",
}


@register.filter
def voucher_label(value):
    return VOUCHER_LABELS.get(value, value)


@register.filter
def get_item(mapping, key):
    """Dict lookup by variable key in templates."""
    if hasattr(mapping, "get"):
        return mapping.get(key)
    return None


@register.filter
def indent(depth):
    """بادئة إزاحة لتصنيف شجري داخل القائمة المنسدلة."""
    try:
        return "— " * int(depth)
    except (TypeError, ValueError):
        return ""
