"""نقطة البيع (كاشير): وردية تُفتح بعهدة وتُقفل بمطابقة الدرج (مهمة ٢٠ موجة ٢).

البيع في نقطة البيع ليس مسارًا محاسبيًا جديدًا: هو نفس ``create_invoice`` +
``post_invoice`` + ``post_payment``، والوردية تلتف حولهما لتجميع النقد ومطابقته.
فلا يوجد رقم مبيعات مخزَّن بجانب الفواتير، ولا قيد خاص بنقطة البيع.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import PosSale, PosShift
from apps.ledger.payments import RECEIPT, post_payment
from apps.ledger.services import PostingError

ZERO = Decimal("0")
MONEY = Decimal("0.0001")


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(MONEY)


def open_shift(company, *, user, opening_cash=0):
    """فتح وردية جديدة. وردية مفتوحة للمستخدم نفسه تمنع فتح ثانية."""
    if PosShift.objects.filter(company=company, user=user, status="open").exists():
        raise PostingError("SHIFT_ALREADY_OPEN", "لديك وردية مفتوحة بالفعل — أقفلها قبل فتح غيرها.")
    opening = _q(opening_cash)
    if opening < 0:
        raise PostingError("INVALID_AMOUNT", "عهدة البداية لا تكون سالبة.")
    return PosShift.objects.create(company=company, user=user, opening_cash=opening)


def shift_totals(shift):
    """أرقام الوردية من مبيعاتها: العدد، الإجمالي، النقدي، غير النقدي، والمتوقع في الدرج."""
    sales = list(shift.sales.all())
    cash = _q(sum((sale.amount for sale in sales if sale.is_cash), ZERO))
    other = _q(sum((sale.amount for sale in sales if not sale.is_cash), ZERO))
    return {
        "count": len(sales),
        "total": _q(cash + other),
        "cash": cash,
        "other": other,
        "opening_cash": _q(shift.opening_cash),
        "expected_cash": _q(shift.opening_cash + cash),
    }


def sell(company, shift, *, lines, method=None, tendered=0, customer_name="", posting_date=None,
         cost_center=None, warehouse=None, actor=None, request_id=""):
    """بيع سريع: فاتورة معتمدة + سند قبض بالكامل + سطر في الوردية.

    ``lines`` قائمة قواميس (description, quantity, unit_price, item?, discount_percent?).
    """
    if shift.status != "open":
        raise PostingError("SHIFT_CLOSED", "الوردية مقفلة — افتح وردية جديدة قبل البيع.")
    if method is not None and method.company_id != company.id:
        raise PostingError("COMPANY_MISMATCH", "طريقة الدفع لا تنتمي إلى هذه الشركة.")
    clean = []
    for line in lines:
        quantity = Decimal(line.get("quantity") or 0)
        unit_price = Decimal(line.get("unit_price") or 0)
        if quantity <= 0 or unit_price < 0:
            continue
        if quantity == 0 and unit_price == 0:
            continue
        clean.append({
            "description": (line.get("description") or "").strip() or "بند",
            "quantity": quantity,
            "unit_price": unit_price,
            "item": line.get("item"),
            "warehouse": line.get("warehouse") or warehouse,
            "discount_percent": line.get("discount_percent") or 0,
        })
    if not clean:
        raise PostingError("EMPTY_INVOICE", "أضف بندًا واحدًا على الأقل بكمية وسعر.")
    if any(line["item"] is not None and line["warehouse"] is None for line in clean):
        raise PostingError("NO_WAREHOUSE", "اختر المخزن قبل بيع صنف مخزون.")

    with transaction.atomic():
        invoice = create_invoice(
            company, customer_name=customer_name or "عميل نقدي",
            posting_date=posting_date or timezone.localdate(), lines=clean, kind="sales",
            cost_center=cost_center, actor=actor,
        )
        post_invoice(invoice, actor=actor, request_id=request_id)
        amount = _q(invoice.grand_total)
        payment = None
        if amount > 0:
            payment = post_payment(
                company, posting_date=invoice.posting_date, amount=amount, kind=RECEIPT,
                party_name=invoice.customer_name, invoice=invoice, method=method,
                actor=actor, request_id=request_id,
            )
        is_cash = method is None or method.kind == "cash"
        paid = _q(tendered) if tendered else amount
        change = _q(paid - amount) if is_cash and paid > amount else ZERO
        sale = PosSale.objects.create(
            shift=shift, invoice=invoice, payment=payment, method=method, amount=amount,
            tendered=paid if is_cash else amount, change_given=change, is_cash=is_cash,
        )
    return sale


def close_shift(shift, *, counted_cash, note="", actor=None):
    """تقفيل الوردية بمطابقة نقدية: المتوقع من السندات النقدية + العهدة، والفرق يُسجَّل.

    فرق غير صفري يلزمه سبب مكتوب، فلا تُقفل وردية بفرق صامت.
    """
    if shift.status != "open":
        raise PostingError("SHIFT_CLOSED", "الوردية مقفلة بالفعل.")
    counted = _q(counted_cash)
    if counted < 0:
        raise PostingError("INVALID_AMOUNT", "المبلغ المعدود لا يكون سالبًا.")
    totals = shift_totals(shift)
    difference = _q(counted - totals["expected_cash"])
    if difference != 0 and not (note or "").strip():
        raise PostingError("DIFFERENCE_NEEDS_NOTE",
                           f"الفرق {difference} يحتاج سببًا مكتوبًا قبل التقفيل.")
    shift.expected_cash = totals["expected_cash"]
    shift.counted_cash = counted
    shift.difference = difference
    shift.note = (note or "").strip()[:300]
    shift.status = "closed"
    shift.closed_at = timezone.now()
    shift.save(update_fields=["expected_cash", "counted_cash", "difference", "note",
                              "status", "closed_at"])
    return shift
