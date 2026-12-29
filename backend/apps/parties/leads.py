"""عملاء محتملون: إنشاء، متابعة، وتحويل لعميل — التحويل ينشئ Party واحدًا فقط."""
from django.db import transaction

from apps.parties.models import Lead, Party


class LeadError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


@transaction.atomic
def create_lead(company, *, name, phone="", email="", source="other", notes=""):
    name = (name or "").strip()
    if not name:
        raise LeadError("اسم العميل المحتمل مطلوب.")
    if source not in dict(Lead.SOURCES):
        raise LeadError("مصدر غير معروف.")
    lead = Lead(company=company, name=name, email=(email or "").strip(),
                source=source, notes=(notes or "").strip())
    lead.set_phone((phone or "").strip())
    lead.save()
    return lead


@transaction.atomic
def convert_to_party(lead, *, kind="customer"):
    """Turn a lead into a customer party, once. The lead keeps the link back."""
    if lead.status == "won" and lead.converted_party_id:
        raise LeadError("هذا العميل المحتمل تحوّل بالفعل.")
    if kind not in dict(Party.KINDS):
        raise LeadError("نوع الطرف غير معروف.")
    existing = Party.objects.filter(company=lead.company, name=lead.name, kind=kind).first()
    party = existing or Party(company=lead.company, kind=kind, name=lead.name,
                              email=lead.email)
    if existing is None:
        party.set_phone(lead.phone)
        party.save()
    lead.converted_party = party
    lead.status = "won"
    lead.save(update_fields=["converted_party", "status", "updated_at"])
    return party


def set_status(lead, status):
    if status not in dict(Lead.STATUSES):
        raise LeadError("حالة غير معروفة.")
    if lead.status == "won" and status != "won":
        raise LeadError("لا يمكن تغيير حالة عميل محتمل تحوّل لعميل.")
    lead.status = status
    lead.save(update_fields=["status", "updated_at"])
    return lead
