"""Build an ETA Invoice v1.0 payload from a posted NAWAH invoice.

Field names, units and decimal rules come from the official document type page
(https://sdk.invoicing.eta.gov.eg/documents/invoice-v1-0/): amounts allow five
decimals, itemType is GS1 or EGS, and the tax type for VAT is T1 / V009.
"""
from decimal import Decimal, ROUND_HALF_UP

from apps.einvoicing.models import EtaProfile

VAT_TAX_TYPE = "T1"
VAT_SUB_TYPE = "V009"
FIVE = Decimal("0.00001")


class DocumentError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _money(value) -> float:
    return float(Decimal(value or 0).quantize(FIVE, rounding=ROUND_HALF_UP))


def _receiver(invoice):
    party = invoice.party
    tax_id = (party.tax_id if party else "") or ""
    return {
        "type": "B" if tax_id else "P",
        "id": tax_id,
        "name": invoice.customer_name,
        "address": {"country": "EG"},
    }


def build_document(invoice, profile: EtaProfile) -> dict:
    """Return the JSON body the submission API expects for one invoice."""
    if invoice.kind != "sales":
        raise DocumentError("NOT_A_SALES_INVOICE", "الفاتورة الإلكترونية تُرسل لفواتير البيع فقط.")
    if invoice.status == "draft" or invoice.posting_id is None:
        raise DocumentError("NOT_POSTED", "لا تُرسل فاتورة غير مرحّلة.")
    if not profile.ready:
        raise DocumentError("PROFILE_INCOMPLETE", "أكمل ملف الفاتورة الإلكترونية (رقم ضريبي ونشاط) أولًا.")
    if not invoice.lines.exists():
        raise DocumentError("NO_LINES", "الفاتورة بدون سطور.")

    lines = []
    for line in invoice.lines.order_by("line_no"):
        rate = line.tax_rate if line.tax_rate is not None else invoice.tax_rate
        quantity = Decimal(line.quantity or 0)
        unit_price = Decimal(line.unit_price or 0)
        net = Decimal(line.amount or 0)
        # NAWAH stores the rate as a fraction (0.14); ETA wants a percentage (14).
        rate = Decimal(rate or 0)
        tax = (net * rate).quantize(FIVE, rounding=ROUND_HALF_UP)
        item_code = (line.item.code if line.item_id and line.item.code else f"NAWAH-{line.id}")
        lines.append({
            "description": line.description,
            "itemType": "EGS",
            "itemCode": item_code,
            "unitType": "EA",
            "quantity": float(quantity),
            "unitValue": {"currencySold": invoice.company.currency_code or "EGP",
                          "amountEGP": _money(unit_price)},
            "salesTotal": _money(quantity * unit_price),
            "total": _money(net + tax),
            "netTotal": _money(net),
            "taxableItems": [{"taxType": VAT_TAX_TYPE, "amount": _money(tax),
                              "subType": VAT_SUB_TYPE, "rate": float(rate * 100)}],
        })

    return {
        "issuer": {
            "type": "B",
            "id": profile.tax_registration_number,
            "name": invoice.company.name_ar,
            "address": {
                "branchId": profile.branch_id or "0",
                "country": "EG",
                "governate": profile.governate,
                "regionCity": profile.region_city,
                "street": profile.street,
                "buildingNumber": profile.building_number,
            },
        },
        "receiver": _receiver(invoice),
        "documentType": "i",
        "documentTypeVersion": "1.0",
        "dateTimeIssued": f"{invoice.posting_date.isoformat()}T00:00:00Z",
        "taxpayerActivityCode": profile.activity_code,
        "internalId": invoice.doc_number or f"INV-{invoice.id}",
        "invoiceLines": lines,
        "totalSalesAmount": _money(invoice.net_total + invoice.discount_total),
        "totalDiscountAmount": _money(invoice.discount_total),
        "netAmount": _money(invoice.net_total),
        "taxTotals": [{"taxType": VAT_TAX_TYPE, "amount": _money(invoice.vat_total),
                       "subType": VAT_SUB_TYPE, "rate": float(Decimal(invoice.tax_rate or 0) * 100)}],
        "totalAmount": _money(invoice.grand_total),
    }
