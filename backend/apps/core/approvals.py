"""Approval policies and separation of duties (V3.2 §6.1).

Provenance: original code. A posting above a policy threshold is refused
unless a completed approval request exists; the document's creator can never
be its approver.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.models import ApprovalPolicy, ApprovalRequest


class ApprovalRequired(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def policy_for(company, document_type: str, operation: str):
    return ApprovalPolicy.objects.filter(
        company=company, document_type=document_type, operation=operation, is_active=True
    ).order_by("-threshold").first()


def requires_approval(company, document_type: str, operation: str, amount) -> bool:
    policy = policy_for(company, document_type, operation)
    if policy is None or policy.threshold is None:
        return False
    return Decimal(amount or 0) > policy.threshold


def ensure_approved(company, document_type: str, operation: str, amount, *, document_id: str = "",
                    requester=None) -> None:
    """Raise when the amount crosses the policy threshold without an approved request."""
    if not requires_approval(company, document_type, operation, amount):
        return
    request = ApprovalRequest.objects.filter(
        company=company, document_type=document_type, operation=operation,
        document_id=str(document_id), status="approved",
    ).first()
    if request is None:
        policy = policy_for(company, document_type, operation)
        raise ApprovalRequired(
            f"المبلغ يتجاوز حد الموافقة ({policy.threshold}). اطلب موافقة قبل الاعتماد."
        )


def request_approval(company, *, document_type: str, operation: str, document_id: str, amount,
                     requester, reason: str = ""):
    if requester is None:
        raise ApprovalRequired("طلب الموافقة يحتاج مستخدمًا معروفًا.")
    with transaction.atomic():
        request = ApprovalRequest.objects.create(
            company=company, document_type=document_type, operation=operation,
            document_id=str(document_id), amount=Decimal(amount or 0),
            requester=requester, reason=reason[:500], status="pending",
        )
        return request


def approve(request: ApprovalRequest, approver, note: str = ""):
    if request.status != "pending":
        raise ApprovalRequired("هذا الطلب لم يعد معلّقًا.")
    if request.requester_id == getattr(approver, "id", None):
        raise ApprovalRequired("لا يعتمد من أنشأ المستند — فصل المهام.")
    with transaction.atomic():
        request.status = "approved"
        request.approver = approver
        request.decided_at = timezone.now()
        request.note = note[:500]
        request.save(update_fields=["status", "approver", "decided_at", "note"])
    return request


def reject(request: ApprovalRequest, approver, note: str = ""):
    if request.status != "pending":
        raise ApprovalRequired("هذا الطلب لم يعد معلّقًا.")
    with transaction.atomic():
        request.status = "rejected"
        request.approver = approver
        request.decided_at = timezone.now()
        request.note = note[:500]
        request.save(update_fields=["status", "approver", "decided_at", "note"])
    return request
