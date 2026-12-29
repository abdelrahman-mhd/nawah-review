"""تكرار الفواتير: فاتورة شهرية تُنشأ تلقائيًا بلا تدخل (مهمة ٢٢ موجة ٢).

القالب يُصدر فاتورة عادية كاملة (بنود وتاريخ وضريبة) في موعده، ويتقدّم بعدها؛
والتشغيل المتكرر آمن: النداء الثاني في نفس اليوم لا يُصدر شيئًا.
"""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import AccountingPeriod, Membership
from apps.ledger.models import Invoice, RecurringInvoice, RecurringLine
from apps.ledger.recurring import advance_date, issue_once, run_due
from apps.ledger.services import PostingError

from .factories import make_company, make_user


class RecurringTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.user = make_user("recurring@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        AccountingPeriod.objects.create(company=self.company, name="2026",
                                        start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))

    def _template(self, **kwargs):
        defaults = dict(company=self.company, name="إيجار شهري", customer_name="شركة النور",
                        frequency="monthly", start_date=date(2026, 1, 5),
                        next_run_date=date(2026, 1, 5), auto_post=True, created_by=self.user)
        defaults.update(kwargs)
        recurring = RecurringInvoice.objects.create(**defaults)
        RecurringLine.objects.create(recurring=recurring, line_no=1, description="إيجار",
                                     quantity=Decimal("1"), unit_price=Decimal("10000"))
        return recurring

    # ١) تقدّم الموعد: شهري وأسبوعي وربع سنوي مع نهايات الشهر
    def test_advance_date(self):
        self.assertEqual(advance_date(date(2026, 1, 5), "monthly"), date(2026, 2, 5))
        self.assertEqual(advance_date(date(2026, 12, 15), "monthly"), date(2027, 1, 15))
        self.assertEqual(advance_date(date(2026, 1, 31), "monthly"), date(2026, 2, 28))
        self.assertEqual(advance_date(date(2026, 1, 5), "weekly"), date(2026, 1, 12))
        self.assertEqual(advance_date(date(2026, 11, 30), "quarterly"), date(2027, 2, 28))

    # ٢) الإصدار التلقائي يُنشئ فاتورة معتمدة بنفس بنود القالب
    def test_due_template_issues_posted_invoice(self):
        recurring = self._template()
        issued = run_due(company=self.company, today=date(2026, 1, 5), actor=self.user)
        self.assertEqual(len(issued), 1)
        invoice = issued[0][1]
        self.assertEqual(invoice.status, "posted")
        self.assertEqual(invoice.customer_name, "شركة النور")
        self.assertEqual(invoice.posting_date, date(2026, 1, 5))
        self.assertEqual(invoice.lines.count(), 1)
        self.assertGreater(invoice.grand_total, Decimal("10000"))   # مع الضريبة
        recurring.refresh_from_db()
        self.assertEqual(recurring.created_count, 1)
        self.assertEqual(recurring.next_run_date, date(2026, 2, 5))
        self.assertEqual(recurring.last_run_date, date(2026, 1, 5))

    # ٣) التشغيل مرتين في نفس اليوم لا يُصدر فاتورة ثانية
    def test_run_is_idempotent_within_the_day(self):
        self._template()
        run_due(company=self.company, today=date(2026, 1, 5), actor=self.user)
        again = run_due(company=self.company, today=date(2026, 1, 5), actor=self.user)
        self.assertEqual(again, [])
        self.assertEqual(Invoice.objects.filter(company=self.company).count(), 1)

    # ٤) قالب لم يستحق بعد لا يُصدر شيئًا
    def test_future_template_does_nothing(self):
        self._template(start_date=date(2026, 3, 1), next_run_date=date(2026, 3, 1))
        self.assertEqual(run_due(company=self.company, today=date(2026, 1, 5), actor=self.user), [])

    # ٥) القالب الموقوف لا يُصدر
    def test_inactive_template_is_skipped(self):
        self._template(is_active=False)
        self.assertEqual(run_due(company=self.company, today=date(2026, 6, 1), actor=self.user), [])

    # ٦) بعد تاريخ النهاية يتوقف القالب تلقائيًا
    def test_end_date_stops_the_template(self):
        recurring = self._template(end_date=date(2026, 2, 4))
        issued = run_due(company=self.company, today=date(2026, 3, 1), actor=self.user)
        self.assertEqual(len(issued), 1)                    # يناير فقط
        recurring.refresh_from_db()
        self.assertFalse(recurring.is_active)

    # ٧) تعويض ما فات بحد أقصى لكل تشغيل
    def test_catch_up_is_capped(self):
        self._template()
        issued = run_due(company=self.company, today=date(2027, 6, 1), actor=self.user, limit=3)
        self.assertEqual(len(issued), 3)
        recurring = RecurringInvoice.objects.get(pk=issued[0][0].pk)
        self.assertEqual(recurring.created_count, 3)
        self.assertEqual(recurring.next_run_date, date(2026, 4, 5))

    # ٨) الإصدار اليدوي لا يحرّك الموعد القادم (يدوي فقط)
    def test_issue_once_manual(self):
        recurring = self._template()
        invoice = issue_once(recurring, run_date=date(2026, 1, 20), actor=self.user)
        self.assertEqual(invoice.posting_date, date(2026, 1, 20))
        recurring.refresh_from_db()
        self.assertEqual(recurring.next_run_date, date(2026, 1, 5))

    # ٩) قالب بلا بنود يُرفض برسالة واضحة
    def test_template_without_lines_is_refused(self):
        recurring = self._template()
        recurring.lines.all().delete()
        with self.assertRaises(PostingError):
            issue_once(recurring, run_date=date(2026, 1, 5), actor=self.user)


class RecurringPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.user = make_user("recurring-page@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        AccountingPeriod.objects.create(company=self.company, name="2026",
                                        start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")

    # ١٠) إنشاء قالب من الصفحة ثم إصداره تلقائيًا عند فتحها
    def test_create_template_and_auto_issue(self):
        response = self.client.post("/recurring/", {
            "action": "create", "name": "صيانة شهرية", "customer_name": "مصنع الدلتا",
            "frequency": "monthly", "start_date_text": "01/01/2026", "auto_post": "1",
            "description[]": ["صيانة"], "quantity[]": ["1"], "unit_price[]": ["5000"],
        })
        self.assertEqual(response.status_code, 302)
        recurring = RecurringInvoice.objects.get(company=self.company)
        self.assertEqual(recurring.next_run_date, date(2026, 1, 1))
        page = self.client.get("/recurring/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "صيانة شهرية")
        recurring.refresh_from_db()
        self.assertGreaterEqual(recurring.created_count, 1)
        self.assertTrue(Invoice.objects.filter(company=self.company,
                                              customer_name="مصنع الدلتا").exists())

    # ١١) إصدار فوري بالزر ثم إيقاف القالب
    def test_run_now_and_toggle(self):
        recurring = RecurringInvoice.objects.create(
            company=self.company, name="تأمين", customer_name="شركة الأمان",
            frequency="monthly", start_date=date(2026, 6, 1), next_run_date=date(2026, 6, 1),
            auto_post=True, created_by=self.user,
        )
        RecurringLine.objects.create(recurring=recurring, line_no=1, description="قسط تأمين",
                                     quantity=Decimal("1"), unit_price=Decimal("2000"))
        self.client.post("/recurring/", {"action": "run", "id": recurring.pk})
        self.assertTrue(Invoice.objects.filter(company=self.company,
                                              customer_name="شركة الأمان").exists())
        self.client.post("/recurring/", {"action": "toggle", "id": recurring.pk})
        recurring.refresh_from_db()
        self.assertFalse(recurring.is_active)
