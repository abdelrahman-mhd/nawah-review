"""نقطة البيع: وردية تُفتح وتُقفل بمطابقة نقدية (مهمة ٢٠ موجة ٢).

معيار الإنجاز من الخطة: «١٠ فواتير في وردية تُقفل بمطابقة نقدية». الوردية لا
تحتفظ برقم مبيعاتها؛ أرقامها تُجمع من ``PosSale``، وكل بيع فاتورة معتمدة وسند
قبض بالطريقة المختارة.
"""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import AccountingPeriod, Membership
from apps.ledger.models import Invoice, Payment, PaymentMethod, PosSale, PosShift
from apps.ledger.pos import close_shift, open_shift, sell, shift_totals
from apps.ledger.services import PostingError

from .factories import make_company, make_user


class PosShiftTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.user = make_user("cashier@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        AccountingPeriod.objects.create(company=self.company, name="2026-01",
                                        start_date=date(2026, 1, 1), end_date=date(2026, 1, 31))
        self.cash = PaymentMethod.objects.create(company=self.company, name="نقدي", kind="cash",
                                                 account=self.chart["110101"])
        self.card = PaymentMethod.objects.create(company=self.company, name="فيزا", kind="card",
                                                 account=self.chart["110201"])

    def _sell(self, shift, amount="100", method=None, qty="1", price=None, **kwargs):
        price = price or amount
        return sell(self.company, shift, method=method or self.cash, actor=self.user,
                    lines=[{"description": "بند", "quantity": qty, "unit_price": price}], **kwargs)

    # ١) فتح وردية بعهدة، ومنع فتح ثانية لنفس المستخدم
    def test_open_shift_and_refuse_second(self):
        shift = open_shift(self.company, user=self.user, opening_cash="500")
        self.assertEqual(shift.status, "open")
        self.assertEqual(shift.opening_cash, Decimal("500.0000"))
        with self.assertRaises(PostingError):
            open_shift(self.company, user=self.user, opening_cash="0")

    # ٢) البيع يُنشئ فاتورة معتمدة وسند قبض وسطر وردية بنفس المبلغ
    def test_sale_creates_posted_invoice_and_receipt(self):
        shift = open_shift(self.company, user=self.user, opening_cash="0")
        sale = self._sell(shift, amount="230")
        invoice = sale.invoice
        self.assertEqual(invoice.status, "paid")  # سُدِّدت بالكامل داخل الوردية
        self.assertTrue(invoice.doc_number)
        self.assertEqual(sale.amount, Decimal("262.2000"))   # ٢٣٠ + ١٤٪ ضريبة
        self.assertIsNotNone(sale.payment)
        self.assertEqual(sale.payment.kind, "receipt")
        self.assertEqual(sale.payment.amount, Decimal("262.2000"))
        self.assertEqual(sale.payment.method_id, self.cash.id)
        self.assertEqual(PosSale.objects.filter(shift=shift).count(), 1)

    # ٣) المتوقع في الدرج = العهدة + المبيعات النقدية فقط
    def test_expected_cash_counts_only_cash_sales(self):
        shift = open_shift(self.company, user=self.user, opening_cash="500")
        self._sell(shift, amount="100", method=self.cash)
        self._sell(shift, amount="250", method=self.card)
        totals = shift_totals(shift)
        self.assertEqual(totals["count"], 2)
        self.assertEqual(totals["total"], Decimal("399.0000"))       # ١١٤ + ٢٨٥
        self.assertEqual(totals["cash"], Decimal("114.0000"))
        self.assertEqual(totals["other"], Decimal("285.0000"))
        self.assertEqual(totals["expected_cash"], Decimal("614.0000"))

    # ٤) عشر فواتير في وردية تُقفل بمطابقة نقدية تامة
    def test_ten_invoices_close_with_matching_cash(self):
        shift = open_shift(self.company, user=self.user, opening_cash="200")
        for index in range(10):
            self._sell(shift, amount="50", method=self.cash)
        totals = shift_totals(shift)
        self.assertEqual(totals["count"], 10)
        self.assertEqual(totals["expected_cash"], Decimal("770.0000"))   # ٢٠٠ + ١٠×٥٧
        closed = close_shift(shift, counted_cash="770", actor=self.user)
        self.assertEqual(closed.status, "closed")
        self.assertEqual(closed.counted_cash, Decimal("770.0000"))
        self.assertEqual(closed.difference, Decimal("0.0000"))
        self.assertIsNotNone(closed.closed_at)
        self.assertEqual(Invoice.objects.filter(company=self.company, status="paid").count(), 10)
        self.assertEqual(Payment.objects.filter(company=self.company, kind="receipt").count(), 10)

    # ٥) فرق في الدرج بلا سبب مكتوب يُرفض والوردية تبقى مفتوحة
    def test_difference_requires_note(self):
        shift = open_shift(self.company, user=self.user, opening_cash="100")
        self._sell(shift, amount="300")
        with self.assertRaises(PostingError) as ctx:
            close_shift(shift, counted_cash="380", actor=self.user)
        self.assertEqual(ctx.exception.code, "DIFFERENCE_NEEDS_NOTE")
        shift.refresh_from_db()
        self.assertEqual(shift.status, "open")
        self.assertIsNone(shift.counted_cash)

    # ٦) فرق بسبب مكتوب يُسجَّل على الوردية
    def test_difference_with_note_is_recorded(self):
        shift = open_shift(self.company, user=self.user, opening_cash="100")
        self._sell(shift, amount="300")
        closed = close_shift(shift, counted_cash="380", note="باقي لعميل", actor=self.user)
        self.assertEqual(closed.difference, Decimal("-62.0000"))     # ٣٨٠ − (١٠٠ + ٣٤٢)
        self.assertEqual(closed.note, "باقي لعميل")
        self.assertEqual(closed.expected_cash, Decimal("442.0000"))

    # ٧) لا بيع بلا وردية مفتوحة (وردية مقفلة ترفض)
    def test_sale_refused_on_closed_shift(self):
        shift = open_shift(self.company, user=self.user, opening_cash="0")
        close_shift(shift, counted_cash="0", actor=self.user)
        with self.assertRaises(PostingError) as ctx:
            self._sell(shift, amount="75")
        self.assertEqual(ctx.exception.code, "SHIFT_CLOSED")

    # ٨) بيع بلا بنود يُرفض
    def test_sale_without_lines_is_refused(self):
        shift = open_shift(self.company, user=self.user, opening_cash="0")
        with self.assertRaises(PostingError):
            sell(self.company, shift, lines=[], method=self.cash, actor=self.user)

    # ٩) المبلغ المستلم الزائد يُسجَّل كباقٍ للعميل في البيع النقدي
    def test_change_is_recorded_for_cash(self):
        shift = open_shift(self.company, user=self.user, opening_cash="0")
        sale = self._sell(shift, amount="180", tendered="250")
        self.assertEqual(sale.tendered, Decimal("250.0000"))
        self.assertEqual(sale.change_given, Decimal("44.8000"))       # ٢٥٠ − ٢٠٥٫٢٠
        self.assertEqual(shift_totals(shift)["expected_cash"], Decimal("205.2000"))

    # ١٠) تقفيل وردية مقفلة مرة ثانية يُرفض
    def test_closing_twice_is_refused(self):
        shift = open_shift(self.company, user=self.user, opening_cash="0")
        close_shift(shift, counted_cash="0", actor=self.user)
        with self.assertRaises(PostingError):
            close_shift(shift, counted_cash="0", actor=self.user)


class PosPageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.user = make_user("pos-page@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        AccountingPeriod.objects.create(company=self.company, name="2026-01",
                                        start_date=date(2026, 1, 1), end_date=date(2026, 1, 31))
        self.cash = PaymentMethod.objects.create(company=self.company, name="نقدي", kind="cash",
                                                 account=self.chart["110101"])
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")

    # ١١) الصفحة تُصيَّر وتفتح وردية من الفورم
    def test_page_opens_shift_from_form(self):
        page = self.client.get("/pos/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "فتح وردية")
        response = self.client.post("/pos/", {"action": "open", "opening_cash": "250"})
        self.assertEqual(response.status_code, 302)
        shift = PosShift.objects.get(company=self.company)
        self.assertEqual(shift.opening_cash, Decimal("250.0000"))
        page = self.client.get("/pos/")
        self.assertContains(page, "بيع سريع")
        self.assertContains(page, "المتوقع في الدرج")

    # ١٢) بيع من الفورم ثم تقفيل من الفورم بمطابقة
    def test_sale_then_close_from_page(self):
        self.client.post("/pos/", {"action": "open", "opening_cash": "100"})
        response = self.client.post("/pos/", {
            "action": "sale", "customer_name": "أحمد", "method": self.cash.id,
            "tendered": "300", "description[]": ["قهوة", ""], "quantity[]": ["2", ""],
            "unit_price[]": ["100", ""],
        })
        self.assertEqual(response.status_code, 302)
        sale = PosSale.objects.get(shift__company=self.company)
        self.assertEqual(sale.invoice.customer_name, "أحمد")
        # ٢ × ١٠٠ + ضريبة القيمة المضافة القياسية = ٢٢٨
        self.assertEqual(sale.amount, Decimal("228.0000"))
        self.assertEqual(sale.change_given, Decimal("72.0000"))

        page = self.client.get("/pos/")
        self.assertContains(page, sale.invoice.doc_number)
        self.assertContains(page, "328.00")          # المتوقع في الدرج = 100 + 228

        response = self.client.post("/pos/", {"action": "close", "counted_cash": "328"})
        self.assertEqual(response.status_code, 302)
        shift = PosShift.objects.get(company=self.company)
        self.assertEqual(shift.status, "closed")
        self.assertEqual(shift.difference, Decimal("0.0000"))

    # ١٣) البيع بلا وردية من الصفحة يظهر كخطأ ولا يُنشئ فاتورة
    def test_sale_without_shift_is_refused_on_page(self):
        response = self.client.post("/pos/", {
            "action": "sale", "method": self.cash.id, "description[]": ["بند"],
            "quantity[]": ["1"], "unit_price[]": ["50"],
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "افتح وردية")
        self.assertEqual(Invoice.objects.filter(company=self.company).count(), 0)
