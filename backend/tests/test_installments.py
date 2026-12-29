"""جدول السداد (أقساط): فاتورة بثلاثة أقساط تُظهر المتأخر منها (مهمة ٢١ موجة ٢).

القسط يحمل تاريخه ومبلغه؛ المدفوع يُستنتج من تسويات الفاتورة، والمتأخر = قسط
فات تاريخه وعليه باقٍ. المجموع يساوي إجمالي الفاتورة بعد المرتجعات بالقرش.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import AccountingPeriod, Membership
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.installments import (create_schedule, overdue_report, schedule_rows,
                                      schedule_summary, split_amounts)
from apps.ledger.models import Installment, PaymentTerm
from apps.ledger.payments import post_payment
from apps.ledger.services import PostingError

from .factories import make_company, make_user


class ScheduleTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.user = make_user("terms@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        AccountingPeriod.objects.create(company=self.company, name="2026-01",
                                        start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))

    def _invoice(self, total="30000", posting=None):
        invoice = create_invoice(
            self.company, customer_name="عميل أقساط",
            posting_date=posting or date.today() - timedelta(days=60),
            lines=[{"description": "توريد", "quantity": "1", "unit_price": total}],
            actor=self.user,
        )
        post_invoice(invoice, actor=self.user)
        return invoice

    # ١) تقسيم المبلغ: متساوٍ، والباقي من التقريب على القسط الأخير
    def test_split_amounts_keeps_the_cent(self):
        self.assertEqual(split_amounts(Decimal("30000"), 3),
                         [Decimal("10000.0000")] * 3)
        parts = split_amounts(Decimal("100.0000"), 3)
        self.assertEqual(sum(parts), Decimal("100.0000"))
        self.assertEqual(parts[0], parts[1])
        self.assertNotEqual(parts[2], parts[0])

    # ٢) جدول من ثلاثة أقساط: تواريخ الاستحقاق والمجموع
    def test_three_installments_schedule(self):
        invoice = self._invoice()
        rows = create_schedule(invoice, count=3, first_due_days=0, interval_days=30,
                              start_date=date(2026, 1, 1))
        self.assertEqual(len(rows), 3)
        self.assertEqual([row.sequence for row in rows], [1, 2, 3])
        self.assertEqual([row.due_date for row in rows],
                         [date(2026, 1, 1), date(2026, 1, 31), date(2026, 3, 2)])
        self.assertEqual(sum(row.amount for row in rows), Decimal("34200.0000"))  # مع الضريبة

    # ٣) لا جدولين لفاتورة واحدة بلا طلب إعادة جدولة
    def test_second_schedule_is_refused(self):
        invoice = self._invoice()
        create_schedule(invoice, count=3)
        with self.assertRaises(PostingError) as ctx:
            create_schedule(invoice, count=2)
        self.assertEqual(ctx.exception.code, "SCHEDULE_EXISTS")

    # ٤) إعادة الجدولة ممنوعة بعد أي سداد
    def test_reschedule_refused_after_payment(self):
        invoice = self._invoice()
        rows = create_schedule(invoice, count=3)
        post_payment(self.company, posting_date=date.today(), amount=rows[0].amount,
                     party_name=invoice.customer_name, invoice=invoice, actor=self.user)
        with self.assertRaises(PostingError) as ctx:
            create_schedule(invoice, count=2, replace=True)
        self.assertEqual(ctx.exception.code, "SCHEDULE_HAS_PAYMENTS")

    # ٥) القسط المسدَّد يُعلَّم، والباقي يظهر متأخرًا بعدد أيام التأخير
    def test_paid_and_overdue_rows(self):
        invoice = self._invoice()
        rows = create_schedule(invoice, count=3, first_due_days=0, interval_days=30,
                              start_date=date.today() - timedelta(days=70))
        post_payment(self.company, posting_date=date.today() - timedelta(days=50),
                     amount=rows[0].amount, party_name=invoice.customer_name,
                     invoice=invoice, actor=self.user)
        schedule = schedule_rows(invoice)
        self.assertEqual(schedule[0]["status"], "paid")
        self.assertEqual(schedule[0]["outstanding"], Decimal("0.0000"))
        self.assertEqual(schedule[1]["status"], "overdue")
        self.assertGreater(schedule[1]["days_late"], 0)
        self.assertEqual(schedule[2]["status"], "overdue")

    # ٦) أقساط لم تحن بعد تظهر «قائم» لا متأخرة
    def test_future_installments_are_pending(self):
        invoice = self._invoice()
        create_schedule(invoice, count=3, first_due_days=10, interval_days=30,
                        start_date=date.today())
        schedule = schedule_rows(invoice)
        self.assertTrue(all(row["status"] == "pending" for row in schedule))

    # ٧) ملخص الجدول: عدد المتأخر ومبلغه وأقرب استحقاق قائم
    def test_schedule_summary(self):
        invoice = self._invoice()
        rows = create_schedule(invoice, count=3, first_due_days=0, interval_days=30,
                              start_date=date.today() - timedelta(days=40))
        summary = schedule_summary(invoice)
        self.assertEqual(summary["count"], 3)
        self.assertTrue(summary["has_overdue"])
        # التواريخ: −٤٠ و−١٠ و+٢٠، فالأول والثاني فاتا والثالث لم يحن
        self.assertEqual(summary["overdue_count"], 2)
        self.assertEqual(summary["overdue_amount"], rows[0].amount + rows[1].amount)
        self.assertEqual(summary["next_due"]["sequence"], 3)

    # ٨) تقرير المتأخرات عبر المنشأة مرتّب بالأقدم استحقاقًا
    def test_overdue_report_sorted_by_due_date(self):
        first = self._invoice(total="10000")
        second = self._invoice(total="20000")
        create_schedule(first, count=1, first_due_days=0, interval_days=30,
                        start_date=date.today() - timedelta(days=90))
        create_schedule(second, count=1, first_due_days=0, interval_days=30,
                        start_date=date.today() - timedelta(days=10))
        report = overdue_report(self.company)
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["invoices"], 2)
        self.assertEqual(report["rows"][0]["invoice"].id, first.id)
        self.assertEqual(report["total"],
                         first.installments.first().amount + second.installments.first().amount)

    # ٩) قالب السداد الافتراضي يُستخدم حين لا تُحدَّد أرقام
    def test_default_term_drives_the_schedule(self):
        PaymentTerm.objects.create(company=self.company, name="ثلاثة أقساط", installments_count=3,
                                   first_due_days=5, interval_days=15, is_default=True)
        invoice = self._invoice()
        rows = create_schedule(invoice, start_date=date(2026, 2, 1))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0].due_date, date(2026, 2, 6))
        self.assertEqual(rows[1].due_date, date(2026, 2, 21))

    # ١٠) فاتورة ملغاة لا تُجدَّل
    def test_cancelled_invoice_cannot_be_scheduled(self):
        invoice = self._invoice()
        invoice.status = "cancelled"
        invoice.save(update_fields=["status"])
        with self.assertRaises(PostingError) as ctx:
            create_schedule(invoice, count=3)
        self.assertEqual(ctx.exception.code, "INVOICE_CANCELLED")


class SchedulePageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.user = make_user("terms-page@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        AccountingPeriod.objects.create(company=self.company, name="2026-01",
                                        start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")
        self.invoice = create_invoice(
            self.company, customer_name="عميل متأخر",
            posting_date=date.today() - timedelta(days=75),
            lines=[{"description": "توريد", "quantity": "1", "unit_price": "30000"}],
            actor=self.user,
        )
        post_invoice(self.invoice, actor=self.user)

    # ١١) الجدولة من صفحة الفاتورة ثم ظهور المتأخر في صفحتها
    def test_schedule_from_invoice_page(self):
        response = self.client.post(f"/invoices/{self.invoice.pk}/schedule/", {
            "count": "3", "first_due_days": "0", "interval_days": "30",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Installment.objects.filter(invoice=self.invoice).count(), 3)
        page = self.client.get(f"/invoices/{self.invoice.pk}/")
        self.assertContains(page, "جدول السداد")
        self.assertContains(page, "أقساط متأخرة")
        self.assertContains(page, "متأخر")

    # ١٢) صفحة جدول السداد تعرض المتأخر بالمبلغ وعدد الأيام
    def test_installments_page_shows_overdue(self):
        create_schedule(self.invoice, count=3, first_due_days=0, interval_days=30,
                        start_date=self.invoice.posting_date)
        page = self.client.get("/installments/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "عميل متأخر")
        self.assertContains(page, "أقساط متأخرة")
        self.assertContains(page, "يوم")
