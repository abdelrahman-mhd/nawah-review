"""القوائم المالية: قائمة الدخل والميزانية العمومية — اختبارات القبول (الخطة §٢٫٧)."""
from datetime import date
from decimal import Decimal

from django.test import TestCase, TransactionTestCase

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.returns import return_invoice
from apps.ledger.services import GLLine, post_voucher
from apps.ledger.services import trial_balance as build_trial_balance
from apps.ledger.statements import balance_sheet, income_statement

from .factories import make_company

JAN_FROM, JAN_TO = date(2026, 1, 1), date(2026, 1, 31)


class StatementsTestCase(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company()
        self.cash = self.chart["110101"]
        self.capital = self.chart["3101"]
        self.sales = self.chart["4101"]
        self.cogs = self.chart["5101"]
        self.salary = self.chart["5102"]

        # 1 يناير: المالك يضخ 50,000 نقدية.
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="ST-1",
                     posting_date=date(2026, 1, 1),
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("50000")),
                            GLLine(account_id=self.capital.id, credit=Decimal("50000"))])
        # 5 يناير: مبيعات نقدية 10,000 + تكلفتها 6,000.
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="ST-2",
                     posting_date=date(2026, 1, 5),
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("10000")),
                            GLLine(account_id=self.sales.id, credit=Decimal("10000"))])
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="ST-3",
                     posting_date=date(2026, 1, 5),
                     lines=[GLLine(account_id=self.cogs.id, debit=Decimal("6000")),
                            GLLine(account_id=self.cash.id, credit=Decimal("6000"))])
        # 20 يناير: مصروف رواتب 2,500 نقدًا.
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="ST-4",
                     posting_date=date(2026, 1, 20),
                     lines=[GLLine(account_id=self.salary.id, debit=Decimal("2500")),
                            GLLine(account_id=self.cash.id, credit=Decimal("2500"))])

    # ١) قائمة الدخل = الإيراد − المصروف، مطابقة للميزان بالقرش
    def test_income_statement_matches_trial_balance(self):
        report = income_statement(self.company, JAN_FROM, JAN_TO)
        tb = build_trial_balance(self.company, date_from=JAN_FROM, date_to=JAN_TO)
        revenue = sum(row["closing"] for row in tb["rows"]
                      if row["account__code"].startswith("4"))
        expense = sum(row["closing"] for row in tb["rows"]
                      if row["account__code"].startswith("5"))
        self.assertEqual(report["revenue"]["total"], Decimal("10000.0000"))
        self.assertEqual(report["cogs"]["total"], Decimal("6000.0000"))
        self.assertEqual(report["opex"]["total"], Decimal("2500.0000"))
        self.assertEqual(report["gross_profit"], Decimal("4000.0000"))
        self.assertEqual(report["net_profit"], Decimal("1500.0000"))
        # الميزان يعرض الإيراد دائنًا سالبًا في «ختامي»، فالمقارنة بالقرش:
        self.assertEqual(report["net_profit"], Decimal(str(-(revenue + expense))).quantize(Decimal("0.0001")))

    # ٢) الميزانية متوازنة: الأصول − الالتزامات − الملكية = صفر
    def test_balance_sheet_is_balanced(self):
        report = balance_sheet(self.company, date(2026, 1, 31))
        self.assertTrue(report["balanced"])
        self.assertEqual(report["difference"], Decimal("0.0000"))
        self.assertEqual(report["assets"]["total"], Decimal("51500.0000"))  # 50,000 + 10,000 − 6,000 − 2,500
        self.assertEqual(report["equity"]["total"], Decimal("50000.0000"))
        self.assertEqual(report["profit_derived"], Decimal("1500.0000"))

    # ٣) التراكم: ميزانية اليوم = ميزانية أمس + حركة اليوم
    def test_balance_sheet_accumulates(self):
        yesterday = balance_sheet(self.company, date(2026, 1, 19))
        today = balance_sheet(self.company, date(2026, 1, 20))
        movement = today["assets"]["total"] - yesterday["assets"]["total"]
        self.assertEqual(movement, Decimal("-2500.0000"))  # مصروف نقدي
        self.assertEqual(today["profit_derived"] - yesterday["profit_derived"], Decimal("-2500.0000"))
        self.assertEqual(today["equity"]["total"], yesterday["equity"]["total"])

    # ٤) منشأة بلا حركة: أصفار بلا خطأ
    def test_empty_company_returns_zeros(self):
        company, _chart = make_company(name="شركة بلا حركة")
        pl = income_statement(company, JAN_FROM, JAN_TO)
        bs = balance_sheet(company, date(2026, 1, 31))
        self.assertEqual(pl["net_profit"], Decimal("0.0000"))
        self.assertIsNone(pl["net_margin"])
        self.assertEqual(bs["assets"]["total"], Decimal("0.0000"))
        self.assertEqual(bs["difference"], Decimal("0.0000"))
        self.assertTrue(bs["balanced"])

    # ٥) فترة مقفولة: أرقامها لا تتغير بعد قفلها
    def test_closed_period_numbers_do_not_move(self):
        before = income_statement(self.company, JAN_FROM, JAN_TO)
        post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="ST-FEB",
                     posting_date=date(2026, 2, 3),
                     lines=[GLLine(account_id=self.salary.id, debit=Decimal("900")),
                            GLLine(account_id=self.cash.id, credit=Decimal("900"))])
        after = income_statement(self.company, JAN_FROM, JAN_TO)
        self.assertEqual(before["net_profit"], after["net_profit"])
        self.assertEqual(before["revenue"]["total"], after["revenue"]["total"])

    # ٦) فاتورة مرتجعة: تُخصم من الإيراد بمنطق الدفتر لا بحساب مستقل
    def test_returned_invoice_reduces_revenue(self):
        invoice = create_invoice(self.company, customer_name="مؤسسة النور",
                                 posting_date=date(2026, 1, 10),
                                 lines=[{"description": "توريد", "quantity": "2", "unit_price": "1000"}])
        post_invoice(invoice)
        gross_before = income_statement(self.company, JAN_FROM, JAN_TO)["revenue"]["total"]
        return_invoice(invoice, posting_date=date(2026, 1, 12), reason="بضاعة معيبة")
        after = income_statement(self.company, JAN_FROM, JAN_TO)
        # الإيراد نزل بقيمة الفاتورة كاملة (2 × 1000) عبر مردودات المبيعات في نفس الجذر
        self.assertEqual(after["revenue"]["total"], gross_before - Decimal("2000.0000"))
        self.assertTrue(balance_sheet(self.company, date(2026, 1, 31))["balanced"])
    # ٥) الحسابات ذات الرصيد صفر لا تُعرض كصفوف، والإجمالي لا يتأثر
    def test_zero_balance_accounts_are_hidden(self):
        report = balance_sheet(self.company, date(2026, 1, 31))
        codes = {row["code"] for row in report["assets"]["rows"]}
        self.assertIn("110101", codes)      # الصندوق: رصيد 51,500
        self.assertNotIn("1102", codes)     # البنوك: صفر
        self.assertNotIn("110401", codes)   # المخزون: صفر
        self.assertEqual(report["assets"]["total"], Decimal("51500.0000"))
        self.assertTrue(report["balanced"])

    # ٦) فترة بلا حركة: قائمة دخل أصفار بلا استثناء، ومؤشر «لا حركة»
    def test_income_statement_empty_period(self):
        report = income_statement(self.company, date(2025, 1, 1), date(2025, 1, 31))
        self.assertFalse(report["has_movement"])
        self.assertEqual(report["revenue"]["total"], Decimal("0.0000"))
        self.assertEqual(report["net_profit"], Decimal("0.0000"))
        self.assertIsNone(report["net_margin"])


class StatementPagesTests(TestCase):
    """الصفحتان تفتحان 200 لمالك المنشأة، ومنشأة بلا حركة لا تُرجع 500."""

    def setUp(self):
        from django.test import Client

        self.company, _chart = make_company(name="شركة الصفحات")
        self.user = __import__("tests.factories", fromlist=["make_user"]).make_user()
        from apps.core.models import Membership

        Membership.objects.create(user=self.user, company=self.company, role="owner", is_active=True)
        self.client = Client()
        self.client.force_login(self.user)

    def test_pages_render(self):
        for url in ("/reports/income-statement/", "/reports/balance-sheet/"):
            response = self.client.get(url, HTTP_HOST="testserver")
            self.assertEqual(response.status_code, 200, url)
            self.assertContains(response, "بوصلة", status_code=200)
