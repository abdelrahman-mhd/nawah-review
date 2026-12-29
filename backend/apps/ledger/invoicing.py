"""Sales invoice: the first Phase-1 document on top of the ledger.

Provenance: original code. The tax split comes from apps.tax; the posting path
is the same gateway every voucher uses. ERPNext's invoice doctype is not copied
here yet.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.models import NumberSequence
from apps.core.approvals import ensure_approved
from apps.parties.services import CreditLimitExceeded, check_credit_limit
from apps.core.permissions import require_permission
from apps.ledger.models import Invoice, InvoiceLine, InvoiceTax, Posting
from apps.ledger.services import PostingError
from apps.tax.services import VAT_STANDARD_RATE, post_purchase_vat, post_sales_vat, vat_breakdown


def _next_number(company, posting_date, kind="sales"):
    year = str(posting_date.year)
    doc_type, prefix = ("purchase_invoice", "PINV-") if kind == "purchase" else ("sales_invoice", "INV-")
    sequence, _ = NumberSequence.objects.get_or_create(
        company=company, doc_type=doc_type, fiscal_year=year, defaults={"prefix": prefix}
    )
    return sequence.take()


CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT)


def create_invoice(company, *, customer_name, posting_date, lines, tax_rate=None,
                   kind="sales", party=None, discount_type="none", discount_value=0,
                   discount_on="net", prices_include_tax=False, round_to_egp=False,
                   extra_taxes=None, cost_center=None, tax_template=None, actor=None,
                   invoice=None):
    """Create a draft invoice and compute its totals.

    Line discounts come first, then an invoice-level discount (percent or amount),
    then VAT on the discounted net — the order Egyptian invoices use.
    """
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, company, "invoice.create")
    if not lines:
        raise PostingError("EMPTY_INVOICE", "الفاتورة بلا سطور.")
    # القالب يُنسخ الآن ولا يغيّر فاتورة قديمة: الفاتورة تحفظ نسبتها بنفسها.
    from apps.ledger.models import TaxTemplate

    if tax_template is None:
        tax_template = TaxTemplate.objects.filter(company=company, is_default=True).first()
    if tax_rate is None:
        tax_rate = tax_template.fraction if tax_template is not None else VAT_STANDARD_RATE
    with transaction.atomic():
        if invoice is not None:
            # تعديل مسودة: نفس حساب الإجماليات، بس على فاتورة قائمة.
            if invoice.status != "draft":
                raise PostingError("NOT_DRAFT", "الفاتورة معتمدة، مينفعش تتعدّل.")
            invoice.lines.all().delete()
            InvoiceTax.objects.filter(invoice=invoice).delete()
            invoice.customer_name = customer_name or getattr(party, "name", "")
            invoice.posting_date = posting_date
            invoice.kind = kind
            invoice.party = party
            invoice.cost_center = cost_center
            invoice.tax_template = tax_template
            invoice.tax_rate = Decimal(tax_rate)
            invoice.discount_type = discount_type or "none"
            invoice.discount_value = _money(discount_value)
            invoice.discount_on = discount_on or "net"
            invoice.prices_include_tax = bool(prices_include_tax)
            invoice.round_to_egp = bool(round_to_egp)
            invoice.save()
        else:
            invoice = Invoice.objects.create(
                company=company, customer_name=customer_name or getattr(party, "name", ""),
                posting_date=posting_date, kind=kind, party=party, cost_center=cost_center,
                tax_template=tax_template,
                tax_rate=Decimal(tax_rate), discount_type=discount_type or "none",
                discount_value=_money(discount_value), discount_on=discount_on or "net",
                prices_include_tax=bool(prices_include_tax), round_to_egp=bool(round_to_egp),
                created_by=actor if getattr(actor, "pk", None) else None,
            )
        gross = Decimal("0")
        net_base = Decimal("0")
        vat_base = Decimal("0")
        line_discounts = Decimal("0")
        for index, line in enumerate(lines, start=1):
            line_rate = line.get("tax_rate")
            rate = Decimal(invoice.tax_rate if line_rate is None else line_rate)
            amount = _money(Decimal(line["quantity"]) * Decimal(line["unit_price"]))
            if invoice.prices_include_tax and rate:
                line_net = _money(amount / (1 + rate))
                line_vat = _money(amount - line_net)
            else:
                line_net = amount
                line_vat = _money(amount * rate)
            percent = Decimal(line.get("discount_percent") or 0)
            if percent < 0 or percent > 100:
                raise PostingError("INVALID_DISCOUNT", "نسبة الخصم على السطر يجب أن تكون بين ٠ و١٠٠.")
            line_discount = _money(amount * percent / 100)
            InvoiceLine.objects.create(
                invoice=invoice, line_no=index,
                description=line.get("description", "")[:300],
                quantity=Decimal(line["quantity"]), unit_price=Decimal(line["unit_price"]),
                amount=amount, discount_percent=percent, discount_amount=line_discount,
                tax_rate=line_rate, item=line.get("item"), warehouse=line.get("warehouse"),
                cost_center=line.get("cost_center") or cost_center,
            )
            gross += amount
            net_base += line_net
            vat_base += line_vat
            line_discounts += line_discount

        ratio = Decimal("1") if gross == 0 else (gross - line_discounts) / gross
        net_after_lines = _money(net_base * ratio)
        vat_after_lines = _money(vat_base * ratio)
        total_after_lines = _money(net_after_lines + vat_after_lines)

        if invoice.discount_type == "percent":
            if invoice.discount_value < 0 or invoice.discount_value > 100:
                raise PostingError("INVALID_DISCOUNT", "نسبة الخصم على الفاتورة يجب أن تكون بين ٠ و١٠٠.")
            invoice_discount = _money(
                (total_after_lines if invoice.discount_on == "gross" else net_after_lines)
                * invoice.discount_value / 100
            )
        elif invoice.discount_type == "amount":
            invoice_discount = _money(invoice.discount_value)
        else:
            invoice_discount = Decimal("0")

        if invoice_discount and invoice.discount_on == "gross":
            if invoice_discount > total_after_lines:
                raise PostingError("INVALID_DISCOUNT", "خصم الفاتورة أكبر من إجمالي الفاتورة.")
            keep = Decimal("1") - (invoice_discount / total_after_lines)
            invoice.net_total = _money(net_after_lines * keep)
            invoice.vat_total = _money(total_after_lines - invoice_discount - invoice.net_total)
        else:
            if invoice_discount > net_after_lines:
                raise PostingError("INVALID_DISCOUNT", "خصم الفاتورة أكبر من قيمة البنود.")
            invoice.net_total = _money(net_after_lines - invoice_discount)
            keep = Decimal("1") if net_after_lines == 0 else invoice.net_total / net_after_lines
            invoice.vat_total = _money(vat_after_lines * keep)

        invoice.discount_total = _money(line_discounts + invoice_discount)
        extra_total = Decimal("0")
        for tax in extra_taxes or []:
            rate = Decimal(tax.get("rate") or 0)
            amount = _money(invoice.net_total * rate)
            if amount == 0:
                continue
            InvoiceTax.objects.create(invoice=invoice, name=tax.get("name", "ضريبة")[:100],
                                      rate=rate, amount=amount, account=tax.get("account"))
            extra_total += amount
        invoice.grand_total = _money(invoice.net_total + invoice.vat_total + extra_total)
        if invoice.round_to_egp:
            rounded = invoice.grand_total.quantize(Decimal("1"))
            invoice.rounding = _money(rounded - invoice.grand_total)
            invoice.grand_total = rounded
        invoice.save(update_fields=["net_total", "vat_total", "grand_total", "discount_total", "rounding"])
    return invoice


def post_invoice(invoice, actor=None, request_id=""):
    """Post a draft invoice: number it, then write receivable / revenue / VAT."""
    if actor is not None and getattr(actor, "pk", None):
        require_permission(actor, invoice.company, "invoice.post")
    if invoice.status != "draft":
        raise PostingError("ALREADY_POSTED", "هذه الفاتورة معتمدة بالفعل.")
    if invoice.kind == "sales" and invoice.party_id:
        try:
            check_credit_limit(invoice.party, invoice.grand_total)
        except CreditLimitExceeded as exc:
            raise PostingError("CREDIT_LIMIT_EXCEEDED", exc.message) from exc
    ensure_approved(
        invoice.company, "Invoice", "post", invoice.grand_total,
        document_id=str(invoice.id), requester=actor,
    )
    with transaction.atomic():
        if not invoice.doc_number:
            invoice.doc_number = _next_number(invoice.company, invoice.posting_date, invoice.kind)
            invoice.save(update_fields=["doc_number"])
        posting = _post_from_totals(invoice, actor=actor, request_id=request_id)
        if invoice.kind == "sales":
            from apps.stock.posting import post_cogs

            post_cogs(invoice, actor=actor, request_id=request_id)
        invoice.status = "posted"
        invoice.posting = posting
        invoice.posted_at = timezone.now()
        invoice.save(update_fields=["status", "posting", "posted_at"])
    return posting


def _center_split(invoice, total):
    """توزيع صافي الفاتورة على مراكز سطورها (الخطة §٢٫٨).

    سطر واحد أو مركز واحد = مبلغ واحد كما هو اليوم بلا أي تغيير في الأرقام.
    عدة مراكز: توزيع نسبي بأوزان قيمة السطور، والباقي (فروق التقريب) على أكبر
    مركز، فيبقى المجموع مساويًا لصافي الفاتورة بالقرش.
    """
    header_center = invoice.cost_center_id
    weights = {}
    for line in invoice.lines.all().order_by("line_no"):
        center = line.cost_center_id or header_center
        weight = (line.amount or Decimal("0")) - (line.discount_amount or Decimal("0"))
        weights[center] = weights.get(center, Decimal("0")) + weight
    if not weights or len(weights) == 1:
        return [(next(iter(weights), header_center), total)]

    positive = {center: weight for center, weight in weights.items() if weight > 0}
    if not positive:
        return [(header_center, total)]
    basis = sum(positive.values())
    ordered = sorted(positive.items(), key=lambda item: (-item[1], str(item[0])))
    shares, allocated = [], Decimal("0")
    for center, weight in ordered[:-1]:
        share = _money(total * weight / basis)
        shares.append((center, share))
        allocated += share
    shares.append((ordered[-1][0], _money(total - allocated)))
    return shares


def _post_from_totals(invoice, *, actor=None, request_id=""):
    """Post the invoice from its stored totals.

    Used instead of post_sales_vat so a mixed-rate invoice (exempt lines), an
    inclusive-price invoice and a rounded invoice all post exactly the figures
    the customer sees.
    """
    from apps.accounts.models import Account
    from apps.ledger.services import GLLine, PostingError, post_voucher

    def first(**filters):
        return Account.objects.filter(company=invoice.company, is_group=False,
                                      deleted_at__isnull=True, **filters).first()

    party_type = "payable" if invoice.kind == "purchase" else "receivable"
    party_account = first(account_type=party_type)
    revenue = first(root_type="expense" if invoice.kind == "purchase" else "income")
    tax = first(account_type="tax")
    if not (party_account and revenue):
        raise PostingError("TAX_ACCOUNTS_MISSING", "شجرة الحسابات ناقصة لترحيل الفاتورة.")

    lines = []
    center = invoice.cost_center_id
    split = _center_split(invoice, invoice.net_total)
    if invoice.kind == "purchase":
        lines.append(GLLine(account_id=party_account.id, credit=invoice.grand_total,
                            cost_center_id=center, remarks="موردون"))
        for center_id, amount in split:
            if amount:
                lines.append(GLLine(account_id=revenue.id, debit=amount,
                                    cost_center_id=center_id, remarks="مصروفات"))
        if invoice.vat_total and tax:
            lines.append(GLLine(account_id=tax.id, debit=invoice.vat_total,
                                cost_center_id=center, remarks="ضريبة مشتريات"))
    else:
        lines.append(GLLine(account_id=party_account.id, debit=invoice.grand_total,
                            cost_center_id=center, remarks="عملاء"))
        for center_id, amount in split:
            if amount:
                lines.append(GLLine(account_id=revenue.id, credit=amount,
                                    cost_center_id=center_id, remarks="إيراد"))
        if invoice.vat_total and tax:
            lines.append(GLLine(account_id=tax.id, credit=invoice.vat_total,
                                cost_center_id=center, remarks="ضريبة قيمة مضافة"))

    for tax_row in invoice.taxes.all():
        target = tax_row.account or tax
        if target is None:
            continue
        if invoice.kind == "purchase":
            lines.append(GLLine(account_id=target.id, debit=tax_row.amount, remarks=tax_row.name))
        else:
            lines.append(GLLine(account_id=target.id, credit=tax_row.amount, remarks=tax_row.name))

    if invoice.rounding:
        round_off = invoice.company.round_off_account
        if round_off is None:
            raise PostingError("NO_ROUND_OFF_ACCOUNT", "لا يوجد حساب لفروق التقريب في إعدادات الشركة.")
        if invoice.rounding < 0:
            lines.append(GLLine(account_id=round_off.id, debit=-invoice.rounding, remarks="تقريب الفاتورة"))
        else:
            lines.append(GLLine(account_id=round_off.id, credit=invoice.rounding, remarks="تقريب الفاتورة"))

    return post_voucher(
        company=invoice.company,
        voucher_type="Purchase Invoice" if invoice.kind == "purchase" else "Sales Invoice",
        voucher_id=invoice.doc_number, posting_date=invoice.posting_date, lines=lines,
        actor=actor, request_id=request_id, allow_rounding=False, permission=None,
    )
