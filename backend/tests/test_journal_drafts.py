"""القيود اليومية: مسودة قابلة للتعديل والحذف، وتوازن قبل الحفظ، والمرحّل مقفول."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase
from django.urls import reverse

from apps.accounts.models import Account
from apps.core.models import Membership
from apps.ledger.models import JournalEntry, JournalLine
from apps.ledger.services import post_journal

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class JournalDraftTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة القيود")
        self.owner = make_user("journal-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        self.cash = Account.objects.create(company=self.company, code="9101", name_ar="خزنة",
                                           root_type="asset", account_type="cash")
        self.capital = Account.objects.create(company=self.company, code="9102", name_ar="رأس المال",
                                              root_type="equity")

    def _payload(self, amount="100", credit_amount="100", notes="قيد اختبار"):
        return {
            "posting_date_text": "29/12/2026",
            "notes": notes,
            "account[]": [str(self.cash.id), str(self.capital.id)],
            "debit[]": [amount, "0"],
            "credit[]": ["0", credit_amount],
            "description[]": ["إيداع", "رأس مال"],
        }

    def _draft(self, **overrides):
        payload = self._payload()
        payload.update(overrides)
        self.client.post(reverse("journal_create"), payload)
        return JournalEntry.objects.filter(company=self.company).order_by("-id").first()

    # ---------- الإنشاء ----------

    def test_a_balanced_draft_is_saved_with_its_lines(self):
        journal = self._draft()
        self.assertIsNotNone(journal)
        self.assertEqual(journal.status, "draft")
        self.assertEqual(journal.lines.count(), 2)
        self.assertEqual(journal.lines.get(line_no=1).debit, Decimal("100"))

    def test_an_unbalanced_draft_is_refused_and_nothing_is_saved(self):
        response = self.client.post(reverse("journal_create"), self._payload(credit_amount="80"),
                                    follow=True)
        self.assertContains(response, "غير متوازن")
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)

    def test_a_single_line_draft_is_refused(self):
        payload = self._payload()
        payload["account[]"] = [str(self.cash.id)]
        payload["debit[]"] = ["100"]
        payload["credit[]"] = ["0"]
        response = self.client.post(reverse("journal_create"), payload, follow=True)
        self.assertContains(response, "سطرين على الأقل")
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)

    def test_a_negative_amount_is_refused(self):
        response = self.client.post(reverse("journal_create"), self._payload(amount="-100"),
                                    follow=True)
        self.assertContains(response, "سالب")

    # ---------- التعديل ----------

    def test_the_edit_screen_opens_prefilled(self):
        journal = self._draft()
        page = self.client.get(reverse("journal_edit", args=[journal.id]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "إيداع")
        self.assertContains(page, "رأس مال")

    def test_editing_a_draft_replaces_its_lines(self):
        journal = self._draft()
        payload = self._payload(amount="250", credit_amount="250", notes="بعد التعديل")
        self.client.post(reverse("journal_edit", args=[journal.id]), payload)
        journal.refresh_from_db()
        self.assertEqual(journal.notes, "بعد التعديل")
        self.assertEqual(journal.lines.count(), 2)
        self.assertEqual(journal.lines.get(line_no=1).debit, Decimal("250"))

    def test_an_unbalanced_edit_keeps_the_old_lines(self):
        journal = self._draft()
        self.client.post(reverse("journal_edit", args=[journal.id]),
                         self._payload(amount="999", credit_amount="1"))
        journal.refresh_from_db()
        self.assertEqual(journal.lines.get(line_no=1).debit, Decimal("100"))

    def test_a_posted_journal_cannot_be_edited(self):
        journal = self._draft()
        post_journal(journal, actor=self.owner)
        response = self.client.get(reverse("journal_edit", args=[journal.id]), follow=True)
        self.assertContains(response, "مرحّل، مينفعش يتعدّل")

    # ---------- الحذف ----------

    def test_deleting_a_draft_removes_it_and_its_lines(self):
        journal = self._draft()
        self.client.post(reverse("journal_delete", args=[journal.id]))
        self.assertFalse(JournalEntry.objects.filter(pk=journal.pk).exists())
        self.assertEqual(JournalLine.objects.filter(journal_id=journal.pk).count(), 0)

    def test_a_posted_journal_cannot_be_deleted(self):
        journal = self._draft()
        post_journal(journal, actor=self.owner)
        response = self.client.post(reverse("journal_delete", args=[journal.id]), follow=True)
        self.assertContains(response, "مرحّل، مينفعش يتحذف")
        self.assertTrue(JournalEntry.objects.filter(pk=journal.pk).exists())

    # ---------- القائمة ----------

    def test_the_list_offers_edit_and_delete_for_drafts_only(self):
        draft = self._draft()
        posted = self._draft(notes="هيترحّل")
        post_journal(posted, actor=self.owner)
        page = self.client.get(reverse("journal_list"))
        self.assertContains(page, reverse("journal_edit", args=[draft.id]))
        self.assertNotContains(page, reverse("journal_edit", args=[posted.id]))
        self.assertContains(page, reverse("journal_delete", args=[draft.id]))
