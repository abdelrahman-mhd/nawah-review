"""طلبات الشراء: إنشاء، اعتماد بعتبة، ثم إرسال للمورد (الخطة §٢٫٩).

معيار الإنجاز: «طلب فوق العتبة ينتظر موافقة قبل الإرسال للمورد».
الاعتماد يستخدم سياسة الموافقة القائمة (ApprovalPolicy) فلا سياسة ثانية.
"""
from decimal import Decimal

from django.db import transaction

from apps.core.approvals import ensure_approved, request_approval, requires_approval
from apps.core.models import NumberSequence
from apps.ledger.models import PurchaseOrder
from apps.ledger.services import PostingError

DOCUMENT_TYPE = "PurchaseOrder"
OPERATION = "send"


def _next_number(company, order_date):
    sequence, _ = NumberSequence.objects.get_or_create(
        company=company, doc_type="purchase_order", fiscal_year=str(order_date.year),
        defaults={"prefix": "PO-"},
    )
    return sequence.take()


def create_purchase_order(company, *, supplier_name, order_date, lines, party=None,
                          expected_date=None, notes="", cost_center=None, actor=None):
    if not lines:
        raise PostingError("EMPTY_ORDER", "طلب الشراء بلا بنود.")
    with transaction.atomic():
        order = PurchaseOrder.objects.create(
            company=company, supplier_name=(supplier_name or "").strip() or getattr(party, "name", ""),
            party=party, order_date=order_date, expected_date=expected_date, notes=notes or "",
            cost_center=cost_center, created_by=actor if getattr(actor, "pk", None) else None,
        )
        order.doc_number = _next_number(company, order_date)
        order.save(update_fields=["doc_number"])
        for index, line in enumerate(lines, start=1):
            quantity = Decimal(str(line.get("quantity") or 0))
            price = Decimal(str(line.get("unit_price") or 0))
            if quantity <= 0:
                raise PostingError("INVALID_QUANTITY", f"السطر {index}: الكمية يجب أن تكون أكبر من صفر.")
            order.lines.create(
                line_no=index, description=(line.get("description") or "بند")[:300],
                item=line.get("item"), quantity=quantity, unit_price=price,
                amount=(quantity * price).quantize(Decimal("0.0001")),
            )
    return order


def send_to_supplier(order, *, actor=None):
    """إرسال الطلب للمورد: فوق العتبة يحتاج موافقة معتمدة، وتحته يمر مباشرة."""
    if order.status not in ("draft", "pending"):
        raise PostingError("ORDER_NOT_SENDABLE", "هذا الطلب ليس في حالة تسمح بالإرسال.")
    total = Decimal(order.total or 0)
    if requires_approval(order.company, DOCUMENT_TYPE, OPERATION, total):
        try:
            ensure_approved(order.company, DOCUMENT_TYPE, OPERATION, total,
                            document_id=str(order.id), requester=actor)
        except Exception:
            # لا موافقة معتمدة بعد: نسجّل الطلب المعلّق مرة واحدة ونبقى بانتظارها.
            from apps.core.models import ApprovalRequest

            if not ApprovalRequest.objects.filter(
                company=order.company, document_type=DOCUMENT_TYPE, operation=OPERATION,
                document_id=str(order.id), status="pending",
            ).exists():
                try:
                    request_approval(order.company, document_type=DOCUMENT_TYPE, operation=OPERATION,
                                     document_id=str(order.id), amount=total, requester=actor,
                                     reason=f"طلب شراء {order.doc_number}")
                except Exception:
                    # بلا مستخدم معروف لا يمكن تسجيل طلب موافقة — نبقى بانتظارها برسالة واضحة.
                    pass
            order.status = "pending"
            order.save(update_fields=["status"])
            raise PostingError(
                "APPROVAL_REQUIRED",
                f"مبلغ الطلب {total.quantize(Decimal('0.01'))} يتجاوز حد الموافقة — أُرسل طلب موافقة، ولن يُرسل للمورد قبل اعتماده.",
            )
    order.status = "approved"
    order.save(update_fields=["status"])
    return order
