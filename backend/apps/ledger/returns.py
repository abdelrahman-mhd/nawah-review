"""Returns: full or partial credit notes on a posted invoice.

Provenance: original code. The ledger stays append-only, so a return is a
mirror posting dated on the return day and the invoice keeps its history.
A partial return reverses only the returned share of net, VAT and receivable.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction

from apps.core.models import NumberSequence
from apps.core.permissions import require_permission
from apps.ledger.models import Invoice
from apps.ledger.services import GLLine, PostingError, post_voucher, reverse_posting

CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def remaining_total(invoice: Invoice) -> Decimal:
    return _money(invoice.grand_total - invoice.returned_total)


def _line_return_amount(invoice, lines):
    """Validate requested per-line quantities and return (amount, {line_id: qty})."""
    wanted = {}
    for line_id, qty in lines:
        line = invoice.lines.filter(pk=line_id).first()
        if line is None:
            raise PostingError("LINE_NOT_FOUND", f"البند {line_id} لا ينتمي لهذه الفاتورة.")
        qty = Decimal(qty or 0)
        if qty <= 0:
            continue
        available = Decimal(line.quantity or 0) - Decimal(line.returned_qty or 0)
        if qty > available:
            raise PostingError(
                "RETURN_QTY_EXCEEDS_LINE",
                f"البند «{line.description}»: الكمية المرتجعة {qty} أكبر من المتاح {available}.",
            )
        wanted[line.id] = qty
    if not wanted:
        raise PostingError("NO_LINES", "حدّد كمية مرتجعة على بند واحد على الأقل.")
    gross = Decimal("0")
    net_total = Decimal("0")
    vat_total = Decimal("0")
    for line_id, qty in wanted.items():
        line = invoice.lines.get(pk=line_id)
        # صافي الوحدة بعد خصم السطر، عشان المرتجع يساوي نسبة الفاتورة بالظبط.
        quantity = Decimal(line.quantity or 0)
        net_unit = (
            (Decimal(line.amount or 0) - Decimal(line.discount_amount or 0)) / quantity
            if quantity else Decimal(line.unit_price or 0)
        )
        rate = Decimal(line.tax_rate if line.tax_rate is not None else (invoice.tax_rate or 0))
        line_net = _money(net_unit * qty)
        line_vat = _money(line_net * rate)
        net_total += line_net
        vat_total += line_vat
        gross += line_net + line_vat
    return _money(gross), wanted, _money(net_total), _money(vat_total)


def return_invoice(invoice: Invoice, *, amount=None, posting_date=None, reason: str = "",
                   lines=None, actor=None, request_id: str = ""):
    """Return part or all of an invoice.

    `amount` is the VAT-inclusive amount to credit. `lines` is an optional list of
    ``(line_id, quantity)``: the amount is then derived from those quantities and
    each line records its returned quantity.
    """
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, invoice.company, "invoice.reverse")
    if invoice.status == "draft":
        raise PostingError("NOT_POSTED", "لا يمكن رد فاتورة لم تُعتمد بعد. احذف المسودة بدلًا من ذلك.")
    if invoice.status == "returned":
        raise PostingError("ALREADY_RETURNED", "هذه الفاتورة مرتجعة بالكامل بالفعل.")
    if invoice.posting_id is None:
        raise PostingError("NOT_POSTED", "الفاتورة بلا ترحيل، لا يوجد ما يُرد.")

    remaining = remaining_total(invoice)
    line_quantities = {}
    line_net = line_vat = None
    if lines:
        derived, line_quantities, line_net, line_vat = _line_return_amount(invoice, lines)
        amount = derived if amount in (None, "") else _money(amount)
    else:
        amount = remaining if amount in (None, "") else _money(amount)
    if amount <= 0:
        raise PostingError("INVALID_AMOUNT", "مبلغ المرتجع يجب أن يكون أكبر من صفر.")
    if amount > remaining:
        raise PostingError(
            "RETURN_EXCEEDS_REMAINING",
            f"مبلغ المرتجع {amount} أكبر من المتبقي على الفاتورة {remaining}.",
        )

    full = amount == remaining
    with transaction.atomic():
        if full:
            posting = reverse_posting(
                invoice.posting, actor=actor, reason=reason or "مرتجع فاتورة",
                request_id=request_id, posting_date=posting_date,
            )
            invoice.returned_net = invoice.net_total
            invoice.returned_vat = invoice.vat_total
            invoice.returned_total = invoice.grand_total
            invoice.status = "returned"
            for line in invoice.lines.all():
                # الكمية اللي هترجع للمخزن؛ returned_qty بيتحدث مرة واحدة تحت.
                line_quantities[line.id] = (
                    Decimal(line.quantity or 0) - Decimal(line.returned_qty or 0)
                )
        else:
            if line_net is not None:
                net_part, vat_part = line_net, line_vat
            else:
                net_part = _money(amount / (1 + Decimal(invoice.tax_rate or 0)))
                vat_part = _money(amount - net_part)
            posting = _post_partial(invoice, net_part, vat_part, amount, posting_date,
                                    reason=reason, actor=actor, request_id=request_id)
            invoice.returned_net = _money(invoice.returned_net + net_part)
            invoice.returned_vat = _money(invoice.returned_vat + vat_part)
            invoice.returned_total = _money(invoice.returned_total + amount)
            invoice.status = (
                "returned" if _money(invoice.returned_total) >= _money(invoice.grand_total)
                else "partially_returned"
            )
        if line_quantities:
            for line_id, qty in line_quantities.items():
                line = invoice.lines.get(pk=line_id)
                line.returned_qty = _money(Decimal(line.returned_qty or 0) + qty)
                line.save(update_fields=["returned_qty"])
        invoice.save(update_fields=["returned_net", "returned_vat", "returned_total", "status"])
        # البضاعة ترجع للمخزن وتكلفتها تتعكس — قيد مستقل عن قيد الفاتورة.
        from apps.stock.posting import return_cogs

        return_cogs(
            invoice, quantities=line_quantities, posting_date=posting_date, actor=actor,
            request_id=request_id, reason=reason or "مرتجع مبيعات", full=full,
        )
    return posting


def _post_partial(invoice, net_part, vat_part, amount, posting_date, *, reason, actor, request_id):
    from apps.accounts.models import Account

    receivable = Account.objects.filter(
        company=invoice.company, account_type="receivable", is_group=False, deleted_at__isnull=True
    ).first()
    # حساب «مردودات المبيعات» لو موجود في الشجرة، وإلا حساب إيراد الفاتورة نفسه.
    revenue = (
        Account.objects.filter(company=invoice.company, code="4102", deleted_at__isnull=True).first()
        or Account.objects.filter(
            company=invoice.company, root_type="income", is_group=False, deleted_at__isnull=True
        ).first()
    )
    tax = Account.objects.filter(
        company=invoice.company, account_type="tax", is_group=False, deleted_at__isnull=True
    ).first()
    if not (receivable and revenue and tax):
        raise PostingError("TAX_ACCOUNTS_MISSING", "شجرة الحسابات ناقصة لحساب المرتجع.")

    sequence, _ = NumberSequence.objects.get_or_create(
        company=invoice.company, doc_type="credit_note",
        fiscal_year=str((posting_date or invoice.posting_date).year), defaults={"prefix": "CN-"},
    )
    voucher_id = sequence.take()
    lines = [
        GLLine(account_id=revenue.id, debit=net_part, cost_center_id=invoice.cost_center_id,
               remarks=reason or "مرتجع جزئي — إيراد"),
        GLLine(account_id=receivable.id, credit=amount, cost_center_id=invoice.cost_center_id,
               remarks=reason or "مرتجع جزئي — عملاء"),
    ]
    if vat_part > 0:
        lines.append(GLLine(account_id=tax.id, debit=vat_part, remarks="ضريبة مرتجع"))
    return post_voucher(
        company=invoice.company, voucher_type="Credit Note", voucher_id=voucher_id,
        posting_date=posting_date or invoice.posting_date, lines=lines, actor=actor,
        permission=None,
        request_id=request_id, allow_rounding=False,
    )
