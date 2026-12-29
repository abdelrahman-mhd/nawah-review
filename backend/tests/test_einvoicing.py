"""E-invoicing: ETA payload shape, submission flow and the honest live stub."""
from datetime import date

from django.test import Client, TransactionTestCase

from apps.core.models import Membership
from apps.einvoicing.adapters import LiveAdapter, SandboxAdapter
from apps.einvoicing.builder import DocumentError, build_document
from apps.einvoicing.models import EtaDocument, EtaProfile
from apps.einvoicing.services import prepare, submit, submit_pending
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.parties.models import Party

from .factories import make_company, make_user


class EtaPayloadTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.profile = EtaProfile.objects.create(
            company=self.company, tax_registration_number="10201020102", activity_code="9478",
            branch_id="0", governate="القاهرة", region_city="مدينة نصر", street="شارع ١",
            building_number="17", is_active=True,
        )
        self.party = Party.objects.create(company=self.company, kind="customer",
                                          name="مؤسسة النور", tax_id="200123456")
        self.invoice = create_invoice(
            self.company, customer_name="مؤسسة النور", posting_date=date(2026, 12, 20),
            party=self.party,
            lines=[{"description": "توريد أجهزة", "quantity": "2", "unit_price": "1000"}],
        )
        post_invoice(self.invoice)

    def test_payload_matches_the_eta_invoice_shape(self):
        payload = build_document(self.invoice, self.profile)
        self.assertEqual(payload["documentType"], "i")
        self.assertEqual(payload["documentTypeVersion"], "1.0")
        self.assertEqual(payload["issuer"]["type"], "B")
        self.assertEqual(payload["issuer"]["id"], "10201020102")
        self.assertEqual(payload["issuer"]["address"]["country"], "EG")
        self.assertEqual(payload["receiver"]["id"], "200123456")
        self.assertEqual(payload["taxpayerActivityCode"], "9478")
        self.assertEqual(payload["dateTimeIssued"], "2026-12-20T00:00:00Z")
        line = payload["invoiceLines"][0]
        self.assertEqual(line["itemType"], "EGS")
        self.assertEqual(line["taxableItems"][0]["taxType"], "T1")
        self.assertEqual(line["taxableItems"][0]["subType"], "V009")
        self.assertAlmostEqual(line["taxableItems"][0]["amount"], 280.0, places=4)
        self.assertAlmostEqual(payload["netAmount"], 2000.0, places=4)
        self.assertAlmostEqual(payload["taxTotals"][0]["amount"], 280.0, places=4)
        self.assertAlmostEqual(payload["totalAmount"], 2280.0, places=4)

    def test_receiver_without_tax_id_is_a_person(self):
        invoice = create_invoice(self.company, customer_name="عميل فرد",
                                 posting_date=date(2026, 12, 21),
                                 lines=[{"description": "خدمة", "quantity": "1", "unit_price": "100"}])
        post_invoice(invoice)
        payload = build_document(invoice, self.profile)
        self.assertEqual(payload["receiver"]["type"], "P")
        self.assertEqual(payload["receiver"]["id"], "")

    def test_unready_profile_is_refused(self):
        self.profile.is_active = False
        self.profile.save(update_fields=["is_active"])
        with self.assertRaises(DocumentError) as caught:
            build_document(self.invoice, self.profile)
        self.assertEqual(caught.exception.code, "PROFILE_INCOMPLETE")

    def test_draft_invoice_is_refused(self):
        draft = create_invoice(self.company, customer_name="مسودة", posting_date=date(2026, 12, 22),
                               lines=[{"description": "بند", "quantity": "1", "unit_price": "50"}])
        with self.assertRaises(DocumentError) as caught:
            build_document(draft, self.profile)
        self.assertEqual(caught.exception.code, "NOT_POSTED")


class SubmissionFlowTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.profile = EtaProfile.objects.create(
            company=self.company, tax_registration_number="10201020102", activity_code="9478",
            is_active=True,
        )
        self.invoice = create_invoice(self.company, customer_name="عميل", posting_date=date(2026, 12, 20),
                                      lines=[{"description": "بند", "quantity": "1", "unit_price": "500"}])
        post_invoice(self.invoice)

    def test_sandbox_accepts_and_records_the_eta_ids(self):
        document = prepare(self.invoice)
        self.assertEqual(document.status, "queued")
        submit(document)
        document.refresh_from_db()
        self.assertEqual(document.status, "accepted")
        self.assertEqual(len(document.eta_uuid), 26)
        self.assertEqual(len(document.long_id), 42)
        self.assertEqual(document.attempts, 1)

    def test_rejection_is_recorded_and_can_be_retried(self):
        document = prepare(self.invoice)
        submit(document, SandboxAdapter(reject_reason="رقم ضريبي غير صالح"))
        document.refresh_from_db()
        self.assertEqual(document.status, "rejected")
        self.assertEqual(document.last_error, "رقم ضريبي غير صالح")
        submit(document, SandboxAdapter())
        document.refresh_from_db()
        self.assertEqual(document.status, "accepted")
        self.assertEqual(document.attempts, 2)

    def test_live_adapter_refuses_without_credentials(self):
        self.profile.environment = "production"
        self.profile.save(update_fields=["environment"])
        document = prepare(self.invoice)
        submit(document)
        document.refresh_from_db()
        self.assertEqual(document.status, "rejected")
        self.assertIn("غير مضبوطة", document.last_error)
        self.assertFalse(LiveAdapter().configured)

    def test_submit_pending_covers_the_queue(self):
        prepare(self.invoice)
        summary = submit_pending(self.company)
        self.assertEqual(summary, {"accepted": 1, "rejected": 0})
        self.assertEqual(EtaDocument.objects.filter(status="accepted").count(), 1)


class EtaScreenTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.user = make_user("eta@example.com")
        Membership.objects.create(user=self.user, company=self.company, role="accountant")
        self.client = Client()
        self.client.force_login(self.user)

    def test_profile_save_and_prepare_from_the_screen(self):
        saved = self.client.post("/e-invoicing/", {
            "tax_registration_number": "10201020102", "activity_code": "9478",
            "branch_id": "0", "governate": "القاهرة", "region_city": "مدينة نصر",
            "street": "شارع ١", "building_number": "17", "environment": "sandbox",
            "is_active": "on",
        })
        self.assertEqual(saved.status_code, 302)
        invoice = create_invoice(self.company, customer_name="عميل", posting_date=date(2026, 12, 20),
                                 lines=[{"description": "بند", "quantity": "1", "unit_price": "500"}])
        post_invoice(invoice)
        prepared = self.client.post(f"/e-invoicing/prepare/{invoice.id}/")
        self.assertEqual(prepared.status_code, 302)
        document = EtaDocument.objects.get()
        sent = self.client.post(f"/e-invoicing/submit/{document.id}/")
        self.assertEqual(sent.status_code, 302)
        document.refresh_from_db()
        self.assertEqual(document.status, "accepted")
        page = self.client.get("/e-invoicing/")
        self.assertContains(page, "الفاتورة الإلكترونية")
