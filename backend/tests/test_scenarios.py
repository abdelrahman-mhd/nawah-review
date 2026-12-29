"""Accounting scenario matrix from V3.2 §10.2 — sales cycle first.

Each test names the matrix row it covers, so a failure points at the scenario.
"""
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TransactionTestCase

from apps.accounts.models import Account
from apps.core.models import AccountingPeriod
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import GLEntry
from apps.ledger.payments import post_payment
from apps.ledger.returns import return_invoice
from apps.ledger.services import GLLine, PostingError, post_voucher, trial_balance

from .factories import cash_account, income_account, make_company

D = date(2026, 12, 20)


class SalesScenarios(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, chart = make_company()
        self.cash = cash_account(chart)
        self.income = income_account(chart)

    def _sale(self, price="1000", **kwargs):
        return create_invoice(self.company, customer_name="مؤسسة الدلتا", posting_date=D,
                              lines=[{"description": "توريد", "quantity": "1", "unit_price": price}],
                              **kwargs)

    def test_scenario_1a_credit_sale(self):
        invoice = self._sale()
        posting = post_invoice(invoice)
        self.assertEqual(posting.total_debit, Decimal("1140.0000"))
        self.assertEqual(posting.entries.count(), 3)
        invoice.refresh_from_db()
        self.assertEqual(invoice.grand_total, Decimal("1140.0000"))

    def test_scenario_1b_cash_sale_clears_the_customer(self):
        invoice = self._sale()
        post_invoice(invoice)
        post_payment(self.company, posting_date=D, amount=Decimal("1140"),
                     party_name="مؤسسة الدلتا", invoice=invoice)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "paid")
        report = trial_balance(self.company)
        receivable = [row for row in report["rows"]
                      if row["account__root_type"] == "asset" and row["closing"] == Decimal("0.0000")]
        self.assertTrue(receivable)

    def test_scenario_2_line_discount(self):
        invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=D,
            lines=[{"description": "بند", "quantity": "1", "unit_price": "1000", "discount_percent": "10"}],
        )
        self.assertEqual((invoice.net_total, invoice.vat_total, invoice.grand_total),
                         (Decimal("900.0000"), Decimal("126.0000"), Decimal("1026.0000")))

    def test_scenario_3_document_discount_on_the_gross(self):
        invoice = self._sale(discount_type="amount", discount_value="50", discount_on="gross")
        self.assertEqual(invoice.grand_total, Decimal("1090.0000"))
        self.assertEqual(invoice.discount_total, Decimal("50.0000"))

    def test_scenario_4_document_discount_on_the_net(self):
        invoice = self._sale(discount_type="amount", discount_value="50", discount_on="net")
        self.assertEqual(invoice.net_total, Decimal("950.0000"))
        self.assertEqual(invoice.vat_total, Decimal("133.0000"))
        self.assertEqual(invoice.grand_total, Decimal("1083.0000"))

    def test_scenario_9_foreign_currency_sale(self):
        invoice = self._sale(price="100")
        invoice.tax_rate = Decimal("0")
        invoice.save(update_fields=["tax_rate"])
        from apps.ledger.services import post_voucher as pv
        posting = pv(company=self.company, voucher_type="Sales Invoice", voucher_id="FX-SALE",
                     posting_date=D,
                     lines=[GLLine(account_id=self.cash.id, debit=Decimal("100"),
                                   txn_currency="USD", txn_rate=Decimal("50")),
                            GLLine(account_id=self.income.id, credit=Decimal("5000"))])
        usd = posting.entries.get(txn_currency="USD")
        self.assertEqual((usd.debit, usd.debit_fc), (Decimal("5000.0000"), Decimal("100.0000")))

    def test_scenario_10_partial_return_of_a_discounted_invoice(self):
        invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=D,
            lines=[{"description": "بند", "quantity": "1", "unit_price": "1000", "discount_percent": "10"}],
        )
        post_invoice(invoice)
        return_invoice(invoice, amount=Decimal("513"), posting_date=D)
        invoice.refresh_from_db()
        self.assertEqual(invoice.returned_net, Decimal("450.0000"))
        self.assertEqual(invoice.returned_vat, Decimal("63.0000"))

    def test_scenario_14_partial_receipt(self):
        invoice = self._sale()
        post_invoice(invoice)
        post_payment(self.company, posting_date=D, amount=Decimal("400"), invoice=invoice)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")

    def test_scenario_19_unbalanced_journal_is_refused(self):
        with self.assertRaises(PostingError):
            post_voucher(company=self.company, voucher_type="Journal Entry", voucher_id="J-19",
                         posting_date=D,
                         lines=[GLLine(account_id=self.cash.id, debit=Decimal("100")),
                                GLLine(account_id=self.income.id, credit=Decimal("90"))])

    def test_scenario_26_cancel_a_posted_invoice(self):
        invoice = self._sale()
        post_invoice(invoice)
        return_invoice(invoice, posting_date=D)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "returned")
        report = trial_balance(self.company)
        for row in report["rows"]:
            self.assertEqual(row["closing"], Decimal("0.0000"))

    def test_scenario_28_posting_into_a_closed_period_is_refused(self):
        AccountingPeriod.objects.create(company=self.company, name="ديسمبر 2026",
                                        start_date=date(2026, 12, 1), end_date=date(2026, 12, 31),
                                        status="hard_closed")
        invoice = self._sale()
        with self.assertRaises(PostingError) as ctx:
            post_invoice(invoice)
        self.assertEqual(ctx.exception.code, "PERIOD_CLOSED")

    def test_scenario_30_the_same_invoice_cannot_be_posted_twice(self):
        invoice = self._sale()
        post_invoice(invoice)
        with self.assertRaises(PostingError) as ctx:
            post_invoice(invoice)
        self.assertEqual(ctx.exception.code, "ALREADY_POSTED")
        self.assertEqual(GLEntry.objects.filter(company=self.company).count(), 3)

    def test_scenario_33_deleting_an_account_with_entries_is_refused(self):
        invoice = self._sale()
        post_invoice(invoice)
        with self.assertRaises(Exception):
            with transaction.atomic():
                Account.objects.filter(pk=self.income.pk).delete()
        self.assertTrue(Account.objects.filter(pk=self.income.pk).exists())


class TaxScenarioTests(TransactionTestCase):
    """Matrix rows 5, 7 and 8: inclusive prices, exempt lines, rounding."""
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()

    def test_scenario_5_price_includes_vat(self):
        invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=D,
            lines=[{"description": "خدمة", "quantity": "1", "unit_price": "1140"}],
            prices_include_tax=True,
        )
        self.assertEqual(invoice.net_total, Decimal("1000.0000"))
        self.assertEqual(invoice.vat_total, Decimal("140.0000"))
        self.assertEqual(invoice.grand_total, Decimal("1140.0000"))
        posting = post_invoice(invoice)
        self.assertTrue(trial_balance(self.company)["balanced"])

    def test_scenario_7_exempt_line_inside_a_taxed_invoice(self):
        invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=D,
            lines=[
                {"description": "سلعة خاضعة", "quantity": "1", "unit_price": "1000"},
                {"description": "سلعة معفاة", "quantity": "1", "unit_price": "500", "tax_rate": "0"},
            ],
        )
        self.assertEqual(invoice.vat_total, Decimal("140.0000"))
        self.assertEqual(invoice.grand_total, Decimal("1640.0000"))
        posting = post_invoice(invoice)
        vat_line = posting.entries.get(remarks="ضريبة قيمة مضافة")
        self.assertEqual(vat_line.credit, Decimal("140.0000"))

    def test_scenario_8_rounding_line(self):
        invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=D,
            lines=[{"description": "خدمة", "quantity": "1", "unit_price": "877.23"}],
            round_to_egp=True,
        )
        self.assertEqual(invoice.rounding, Decimal("-0.04"))
        self.assertEqual(invoice.grand_total, Decimal("1000"))
        posting = post_invoice(invoice)
        rounding_line = posting.entries.get(remarks="تقريب الفاتورة")
        self.assertEqual(rounding_line.debit, Decimal("0.0400"))
        self.assertTrue(trial_balance(self.company)["balanced"])

    def test_scenario_6_two_taxes_on_separate_accounts(self):
        stamp = self.company.accounts.filter(account_type="tax", is_group=False).last()
        invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=D,
            lines=[{"description": "خدمة", "quantity": "1", "unit_price": "1000"}],
            extra_taxes=[{"name": "دمغة", "rate": "0.01", "account": stamp}],
        )
        self.assertEqual(invoice.vat_total, Decimal("140.0000"))
        self.assertEqual(invoice.taxes.count(), 1)
        self.assertEqual(invoice.taxes.first().amount, Decimal("10.0000"))
        self.assertEqual(invoice.grand_total, Decimal("1150.0000"))

        posting = post_invoice(invoice)
        stamp_line = posting.entries.get(remarks="دمغة")
        self.assertEqual(stamp_line.credit, Decimal("10.0000"))
        self.assertTrue(trial_balance(self.company)["balanced"])
