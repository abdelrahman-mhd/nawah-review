"""Classified cash-flow statement (V3.2 §8): operating, investing, financing.

Provenance: original code. Derived from the general ledger, so the statement
always ties back to the cash accounts: each non-cash account's movement is
reversed into its cash effect, and the three sections must add up to the real
change in cash and bank balances for the period.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from apps.accounts.models import Account
from apps.ledger.models import GLEntry

MONEY = Decimal("0.0001")
CASH_TYPES = {"cash", "bank"}
INVESTING_PREFIXES = ("12",)
FINANCING_PREFIXES = ("22",)  # long-term liabilities; equity is classified by root type

SECTION_LABELS = {
    "operating": "التدفقات النقدية من الأنشطة التشغيلية",
    "investing": "التدفقات النقدية من الأنشطة الاستثمارية",
    "financing": "التدفقات النقدية من الأنشطة التمويلية",
}
SECTION_ORDER = ["operating", "investing", "financing"]


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(MONEY, rounding=ROUND_HALF_UP)


def is_cash(account) -> bool:
    return account.account_type in CASH_TYPES


def classify(account) -> str:
    """Bucket a non-cash account into operating, investing or financing."""
    if is_cash(account):
        return "cash"
    if account.root_type == "equity":
        return "financing"
    code = account.code or ""
    if code.startswith(FINANCING_PREFIXES):
        return "financing"
    if code.startswith(INVESTING_PREFIXES):
        return "investing"
    return "operating"


def _sums(queryset):
    return {
        row["account_id"]: (_q(row["debit"]), _q(row["credit"]))
        for row in queryset.values("account_id").annotate(debit=Sum("debit"), credit=Sum("credit"))
    }


def cash_flow(company, date_from=None, date_to=None):
    """Cash movement for the period, split by activity.

    Indirect derivation: every non-cash account contributes ``credit - debit``
    of its period movement, which is exactly its effect on cash. Cash accounts
    are excluded from the sections and used to prove the totals.
    """
    entries = GLEntry.objects.filter(company=company)
    period = entries
    if date_to:
        period = period.filter(posting_date__lte=date_to)
    if date_from:
        period = period.filter(posting_date__gte=date_from)

    period_sums = _sums(period)
    opening_sums = _sums(entries.filter(posting_date__lt=date_from)) if date_from else {}

    accounts = {account.id: account for account in Account.objects.filter(company=company)}

    sections = {
        key: {"key": key, "label": SECTION_LABELS[key], "rows": [], "total": Decimal("0")}
        for key in SECTION_ORDER
    }
    opening_cash = Decimal("0")
    cash_change = Decimal("0")
    cash_rows = []

    for account_id in sorted(set(opening_sums) | set(period_sums)):
        account = accounts.get(account_id)
        if account is None:
            continue
        open_debit, open_credit = opening_sums.get(account_id, (Decimal("0"), Decimal("0")))
        debit, credit = period_sums.get(account_id, (Decimal("0"), Decimal("0")))
        if is_cash(account):
            opening_balance = open_debit - open_credit
            change = debit - credit
            opening_cash += opening_balance
            cash_change += change
            if opening_balance or change:
                cash_rows.append({
                    "code": account.code,
                    "name": account.name_ar,
                    "opening": _q(opening_balance),
                    "change": _q(change),
                    "closing": _q(opening_balance + change),
                })
            continue
        effect = credit - debit
        if effect == 0:
            continue
        section = sections[classify(account)]
        section["rows"].append({"code": account.code, "name": account.name_ar, "amount": _q(effect)})
        section["total"] += effect

    for section in sections.values():
        section["rows"].sort(key=lambda row: (-abs(row["amount"]), row["code"]))
        section["total"] = _q(section["total"])

    net_change = _q(sum(section["total"] for section in sections.values()))
    return {
        "sections": [sections[key] for key in SECTION_ORDER],
        "operating": sections["operating"],
        "investing": sections["investing"],
        "financing": sections["financing"],
        "cash_rows": sorted(cash_rows, key=lambda row: row["code"]),
        "opening_cash": _q(opening_cash),
        "net_change": net_change,
        "closing_cash": _q(opening_cash + net_change),
        "cash_change": _q(cash_change),
        "balanced": net_change == _q(cash_change),
        "date_from": date_from,
        "date_to": date_to,
    }
