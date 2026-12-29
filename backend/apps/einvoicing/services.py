"""Prepare and submit e-invoices (V3.2 §9)."""
import uuid
from datetime import datetime, timezone as dt_timezone

from django.db import transaction

from apps.einvoicing.adapters import BaseAdapter, adapter_for
from apps.einvoicing.builder import DocumentError, build_document
from apps.einvoicing.models import EtaDocument, EtaProfile


def prepare(invoice) -> EtaDocument:
    """Build (or refresh) the payload for a posted sales invoice."""
    profile = EtaProfile.objects.filter(company=invoice.company).first()
    if profile is None:
        raise DocumentError("NO_PROFILE", "لا يوجد ملف فاتورة إلكترونية لهذه الشركة.")
    payload = build_document(invoice, profile)
    with transaction.atomic():
        document, _ = EtaDocument.objects.update_or_create(
            invoice=invoice,
            defaults={
                "document_uuid": str(uuid.uuid4()),
                "internal_id": payload["internalId"],
                "payload": payload,
                "status": "queued",
                "last_error": "",
            },
        )
    return document


def submit(document: EtaDocument, adapter: BaseAdapter | None = None) -> EtaDocument:
    """Send one document and record what came back."""
    if document.status == "accepted":
        return document
    adapter = adapter or adapter_for(document.invoice.company.eta_profile)
    result = adapter.submit(document.payload)
    document.attempts += 1
    document.last_attempt_at = datetime.now(tz=dt_timezone.utc)
    if result.accepted:
        document.status = "accepted"
        document.submission_uuid = result.submission_uuid
        document.eta_uuid = result.eta_uuid
        document.long_id = result.long_id
        document.last_error = ""
    else:
        document.status = "rejected"
        document.last_error = result.error or "رفض بدون سبب مذكور."
    document.save()
    return document


def submit_pending(company, adapter: BaseAdapter | None = None) -> dict:
    """Submit every queued/rejected document once; returns a small summary."""
    documents = EtaDocument.objects.filter(
        invoice__company=company, status__in=["queued", "rejected"]
    ).select_related("invoice", "invoice__company")
    summary = {"accepted": 0, "rejected": 0}
    for document in documents:
        submit(document, adapter)
        summary["accepted" if document.status == "accepted" else "rejected"] += 1
    return summary
