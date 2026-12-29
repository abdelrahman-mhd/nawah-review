"""Ledger consistency invariants I1, I3, I5 and I6 (V3.2 §5.4).

Runs read-only checks and reports drift; it never repairs anything silently.
"""
from decimal import Decimal

from django.db.models import Sum

from apps.ledger.allocation import invoice_remaining
from apps.ledger.models import GLEntry, Invoice, Posting


def _check(name, ok, detail=""):
    return {"name": name, "ok": bool(ok), "detail": detail}


def check_company(company):
    results = []

    # I1 — an invoice marked paid must have nothing left to collect
    bad_invoices = []
    for invoice in Invoice.objects.filter(company=company, status="paid"):
        if invoice_remaining(invoice) > 0:
            bad_invoices.append(invoice.doc_number or invoice.id)
    results.append(_check("I1", not bad_invoices, f"فواتير مدفوعة ولها متبقي: {bad_invoices}"))

    # I3 — every posting balances (the trigger enforces it; this proves it held)
    unbalanced = []
    for posting in Posting.objects.filter(company=company).annotate(
        debit=Sum("entries__debit"), credit=Sum("entries__credit")
    ):
        if (posting.debit or Decimal("0")) != (posting.credit or Decimal("0")):
            unbalanced.append(posting.id)
    results.append(_check("I3", not unbalanced, f"ترحيلات غير متوازنة: {unbalanced}"))

    # I5 — the whole company's ledger sums to zero
    totals = GLEntry.objects.filter(company=company).aggregate(d=Sum("debit"), c=Sum("credit"))
    difference = (totals["d"] or Decimal("0")) - (totals["c"] or Decimal("0"))
    results.append(_check("I5", difference == 0, f"فرق الدفتر: {difference}"))

    # I6 — open customer balances match the receivable account in the ledger
    open_total = Decimal("0")
    for invoice in Invoice.objects.filter(company=company, kind="sales",
                                          status__in=["posted", "partially_returned"]):
        open_total += max(invoice_remaining(invoice), Decimal("0"))
    receivable = GLEntry.objects.filter(
        company=company, account__account_type="receivable"
    ).aggregate(d=Sum("debit"), c=Sum("credit"))
    gl_receivable = (receivable["d"] or Decimal("0")) - (receivable["c"] or Decimal("0"))
    results.append(_check(
        "I6", open_total == gl_receivable,
        f"مفتوح على الفواتير {open_total} مقابل حساب العملاء {gl_receivable}",
    ))
    # I4 — each item's stored on-hand figures equal the sum of its movements
    from apps.stock.models import Item, StockLedgerEntry

    drifted = []
    for item in Item.objects.filter(company=company):
        row = StockLedgerEntry.objects.filter(item=item).aggregate(q=Sum("qty_change"),
                                                                  v=Sum("value_change"))
        qty = row["q"] or Decimal("0")
        value = row["v"] or Decimal("0")
        if qty != item.qty_on_hand or value != item.stock_value:
            drifted.append(item.code)
    results.append(_check("I4", not drifted, f"أصناف رصيدها لا يطابق حركاتها: {drifted}"))

    return results


def check_all():
    from apps.core.models import Company

    report = {}
    for company in Company.objects.all():
        report[company.name_ar] = check_company(company)
    return report
