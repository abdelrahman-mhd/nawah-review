"""حذف/عكس مجموعة: المسودة تُحذف، المعتمد يُعكس فقط، وكل فشل يُشرح."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import AuditLog, Membership
from apps.ledger.bulk import BulkError, apply, preview
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import Invoice, JournalEntry, JournalLine, Posting
from apps.ledger.services import post_journal

from .factories import cash_account, income_account, make_company, make_user

TODAY = date(2026, 12, 29)


class BulkToolTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company("شركة الأداة")
        self.cash = cash_account(chart)
        self.income = income_account(chart)
        self.owner = make_user("bulk@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

    def draft(self, name="مسودة"):
        return create_invoice(self.company, customer_name=name, posting_date=TODAY,
                              lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}])

    def posted(self, name="معتمدة"):
        invoice = self.draft(name)
        post_invoice(invoice)
        return invoice

    def journal(self):
        entry = JournalEntry.objects.create(company=self.company, posting_date=TODAY)
        JournalLine.objects.create(journal=entry, line_no=1, account=self.cash, debit=Decimal("100"))
        JournalLine.objects.create(journal=entry, line_no=2, account=self.income, credit=Decimal("100"))
        return entry

    def test_preview_separates_eligible_from_out_of_scope(self):
        self.draft()
        self.posted()
        data = preview(self.company, "invoice", "delete_drafts")
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["blocked"], 1)
        reverse_preview = preview(self.company, "invoice", "reverse")
        self.assertEqual(reverse_preview["count"], 1)

    def test_delete_removes_only_drafts(self):
        draft = self.draft()
        posted = self.posted()
        result = apply(self.company, "invoice", "delete_drafts", [draft.id, posted.id], actor=self.owner)
        self.assertEqual(len(result["done"]), 1)
        self.assertEqual(len(result["failed"]), 1)
        self.assertIn("معتمد", result["failed"][0]["error"])
        self.assertFalse(Invoice.objects.filter(id=draft.id).exists())
        self.assertTrue(Invoice.objects.filter(id=posted.id).exists())

    def test_reverse_needs_a_reason(self):
        posted = self.posted()
        with self.assertRaises(BulkError):
            apply(self.company, "invoice", "reverse", [posted.id], actor=self.owner, reason="  ")

    def test_reverse_creates_a_credit_note_and_keeps_the_invoice(self):
        posted = self.posted()
        result = apply(self.company, "invoice", "reverse", [posted.id], actor=self.owner,
                       reason="فاتورة مكررة")
        self.assertEqual(result["failed"], [])
        posted.refresh_from_db()
        self.assertEqual(posted.status, "returned")
        self.assertTrue(Posting.objects.filter(company=self.company, status="reversed").exists())

    def test_reverse_a_posted_journal(self):
        entry = self.journal()
        post_journal(entry, actor=self.owner)
        entry.refresh_from_db()
        self.assertEqual(entry.status, "posted")
        result = apply(self.company, "journal", "reverse", [entry.id], actor=self.owner, reason="قيد خطأ")
        self.assertEqual(result["failed"], [])
        entry.refresh_from_db()
        self.assertEqual(entry.status, "reversed")

    def test_drafts_are_never_reversed(self):
        draft = self.draft()
        result = apply(self.company, "invoice", "reverse", [draft.id], actor=self.owner, reason="محاولة")
        self.assertEqual(result["done"], [])
        self.assertIn("للمعتمد فقط", result["failed"][0]["error"])

    def test_every_run_is_written_to_the_audit_chain(self):
        draft = self.draft()
        apply(self.company, "invoice", "delete_drafts", [draft.id], actor=self.owner)
        self.assertTrue(AuditLog.objects.filter(company=self.company, action="bulk.delete_drafts").exists())

    def test_foreign_ids_are_ignored(self):
        other, _ = make_company("شركة تانية")
        foreign = create_invoice(other, customer_name="برّه", posting_date=TODAY,
                                 lines=[{"description": "بند", "quantity": "1", "unit_price": "50"}])
        with self.assertRaises(BulkError):
            apply(self.company, "invoice", "delete_drafts", [foreign.id], actor=self.owner)

    def test_screen_previews_and_executes(self):
        draft = self.draft()
        page = self.client.get(reverse("bulk_tools"), {"doc_type": "invoice", "action": "delete_drafts"})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "المعاينة")
        response = self.client.post(reverse("bulk_tools"), {
            "doc_type": "invoice", "action": "delete_drafts", "confirm": "1", "ids": [draft.id],
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Invoice.objects.filter(id=draft.id).exists())

    def test_screen_needs_settings_permission(self):
        sales = make_user("bulk-sales@example.com")
        Membership.objects.create(user=sales, company=self.company, role="sales")
        self.client.force_login(sales)
        self.assertEqual(self.client.get(reverse("bulk_tools")).status_code, 403)
