"""استلام بضاعة كمستند يغذي «بضاعة مستلمة لم تُفوتر» (الخطة §٢٫٩، الموجة ١).

معيار الإنجاز: «استلام ثم فاتورة: لا ازدواج في المخزون ولا في الالتزام».
- الترحيل يزيد المخزون مرة واحدة ويفتح التزام GRNI.
- تسجيل فاتورة المورد ينقل الالتزام من GRNI إلى الموردين فقط، ولا يمس المخزون.
- كل خطوة تُنفَّذ مرة واحدة: إعادة الترحيل أو إعادة الفوترة تُرفض برسالة عربية.
"""
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.models import NumberSequence
from apps.ledger.services import PostingError
from apps.stock.grni import clear_grni, receive_without_invoice
from apps.stock.models import StockReceipt
from apps.stock.uom import convert_line

DOC_TYPE = "stock_receipt"


def _next_number(company, receipt_date):
    sequence, _ = NumberSequence.objects.get_or_create(
        company=company, doc_type=DOC_TYPE, fiscal_year=str(receipt_date.year),
        defaults={"prefix": "GRN-"},
    )
    return sequence.take()


def _clean_lines(lines):
    cleaned = []
    for index, line in enumerate(lines or [], start=1):
        item = line.get("item")
        warehouse = line.get("warehouse")
        if item is None or warehouse is None:
            raise PostingError("RECEIPT_LINE_INCOMPLETE",
                               f"السطر {index}: اختر الصنف والمخزن.")
        try:
            converted = convert_line(item, qty=line.get("qty") or 0, rate=line.get("rate") or 0,
                                     uom=line.get("uom") or "")
        except PostingError as exc:
            raise PostingError(exc.code, f"السطر {index}: {exc.message}") from None
        qty, rate = converted["qty"], converted["rate"]
        if qty <= 0:
            raise PostingError("INVALID_QUANTITY", f"السطر {index}: الكمية يجب أن تكون أكبر من صفر.")
        if rate < 0:
            raise PostingError("INVALID_RATE", f"السطر {index}: سعر الوحدة لا يكون سالبًا.")
        cleaned.append({"item": item, "warehouse": warehouse, "qty": qty, "rate": rate,
                        "uom": converted["uom"], "entered_qty": converted["entered_qty"],
                        "amount": (qty * rate).quantize(Decimal("0.0001"))})
    if not cleaned:
        raise PostingError("EMPTY_RECEIPT", "مستند الاستلام بلا سطور.")
    return cleaned


def create_receipt(company, *, receipt_date, lines, supplier_name="", party=None,
                   purchase_order=None, cost_center=None, notes="", actor=None):
    """مستند استلام في حالة مسودة — لا يمس المخزون ولا الدفتر قبل الترحيل."""
    cleaned = _clean_lines(lines)
    with transaction.atomic():
        receipt = StockReceipt.objects.create(
            company=company, receipt_date=receipt_date,
            supplier_name=(supplier_name or "").strip() or getattr(party, "name", ""),
            party=party, purchase_order=purchase_order, cost_center=cost_center,
            notes=(notes or "")[:300],
            total=sum(line["amount"] for line in cleaned),
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        receipt.doc_number = _next_number(company, receipt_date)
        receipt.save(update_fields=["doc_number"])
        for index, line in enumerate(cleaned, start=1):
            receipt.lines.create(line_no=index, item=line["item"], warehouse=line["warehouse"],
                                 qty=line["qty"], rate=line["rate"], amount=line["amount"],
                                 uom=line.get("uom", ""),
                                 entered_qty=line.get("entered_qty") or line["qty"])
    return receipt


def post_receipt(receipt, *, actor=None, request_id=""):
    """ترحيل الاستلام: مخزون مدين / GRNI دائن — مرة واحدة فقط."""
    if receipt.status != "draft":
        raise PostingError("RECEIPT_ALREADY_POSTED",
                           f"مستند الاستلام {receipt.doc_number} مُرحَّل بالفعل؛ لا يُرحَّل مرتين.")
    lines = [{"item": line.item, "warehouse": line.warehouse, "qty": line.qty, "rate": line.rate}
             for line in receipt.lines.select_related("item", "warehouse").order_by("line_no")]
    if not lines:
        raise PostingError("EMPTY_RECEIPT", "مستند الاستلام بلا سطور.")
    posting, total = receive_without_invoice(
        receipt.company, lines=lines, posting_date=receipt.receipt_date,
        supplier_name=receipt.supplier_name or receipt.doc_number,
        voucher_id=receipt.doc_number, cost_center_id=receipt.cost_center_id,
        actor=actor, request_id=request_id,
    )
    receipt.status = "posted"
    receipt.posting = posting
    receipt.total = total
    receipt.posted_at = timezone.now()
    receipt.save(update_fields=["status", "posting", "total", "posted_at"])
    return posting, total


def invoice_receipt(receipt, *, invoice_number="", invoice_date=None, vat_amount=0,
                    actor=None, request_id=""):
    """وصول فاتورة المورد: GRNI مدين / الموردون دائن (والضريبة إن وُجدت).

    المخزون لا يُمس هنا، والالتزام لا يتضاعف: نفس المبلغ ينتقل من GRNI إلى الموردين.
    """
    if receipt.status == "draft":
        raise PostingError("RECEIPT_NOT_POSTED",
                           "لا تُسجَّل فاتورة المورد قبل ترحيل الاستلام.")
    if receipt.status == "invoiced":
        raise PostingError("RECEIPT_ALREADY_INVOICED",
                           f"مستند الاستلام {receipt.doc_number} مرتبط بفاتورة بالفعل.")
    amount = Decimal(receipt.total or 0)
    if amount <= 0:
        raise PostingError("INVALID_AMOUNT", "قيمة الاستلام يجب أن تكون أكبر من صفر.")
    vat = Decimal(str(vat_amount or 0))
    if vat < 0:
        raise PostingError("INVALID_VAT", "ضريبة الفاتورة لا تكون سالبة.")
    posting = clear_grni(
        receipt.company, amount=amount, posting_date=invoice_date or date.today(),
        supplier_name=receipt.supplier_name or receipt.doc_number,
        vat_amount=vat, voucher_id=receipt.doc_number, cost_center_id=receipt.cost_center_id,
        actor=actor, request_id=request_id,
    )
    receipt.status = "invoiced"
    receipt.invoice_number = (invoice_number or "")[:60]
    receipt.invoice_date = invoice_date or date.today()
    receipt.vat_amount = vat
    receipt.invoice_posting = posting
    receipt.invoiced_at = timezone.now()
    receipt.save(update_fields=["status", "invoice_number", "invoice_date", "vat_amount",
                                "invoice_posting", "invoiced_at"])
    return posting
