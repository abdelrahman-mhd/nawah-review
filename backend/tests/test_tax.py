"""Egyptian VAT: 14% standard rate and the sale posting it produces."""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase, TransactionTestCase

from apps.ledger.services import PostingError, trial_balance
from apps.tax.services import VAT_STANDARD_RATE, post_sales_vat, vat_breakdown

from .factories import make_company

POSTING_DATE = date(2026, 12, 20)


class VatMathTests(SimpleTestCase):
    def test_standard_rate_is_fourteen_percent(self):
        self.assertEqual(VAT_STANDARD_RATE, Decimal("0.14"))
        result = vat_breakdown("1000")
        self.assertEqual(result["vat"], Decimal("140.00"))
        self.assertEqual(result["total"], Decimal("1140.00"))

    def test_inclusive_amount(self):
        result = vat_breakdown("1140", inclusive=True)
        self.assertEqual(result["net"], Decimal("1000.00"))
        self.assertEqual(result["vat"], Decimal("140.00"))

    def test_rounding_is_half_up_to_the_cent(self):
        self.assertEqual(vat_breakdown("99.99")["vat"], Decimal("14.00"))
        self.assertEqual(vat_breakdown("0.10")["vat"], Decimal("0.01"))

    def test_zero_rated_supply(self):
        self.assertEqual(vat_breakdown("500", rate=0)["vat"], Decimal("0.00"))


class SalesVatPostingTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()

    def test_sale_posts_three_lines_and_balances(self):
        posting, breakdown = post_sales_vat(
            self.company, POSTING_DATE, Decimal("1000"), voucher_id="INV-1"
        )
        self.assertEqual(breakdown["total"], Decimal("1140.00"))
        self.assertEqual(posting.entries.count(), 3)
        report = trial_balance(self.company)
        self.assertTrue(report["balanced"])
        self.assertEqual(report["total_debit"], Decimal("1140.0000"))

        receivable = posting.entries.get(remarks="فاتورة بيع")
        tax_line = posting.entries.get(remarks="ضريبة قيمة مضافة ١٤٪")
        self.assertEqual(receivable.debit, Decimal("1140.0000"))
        self.assertEqual(tax_line.credit, Decimal("140.0000"))

    def test_missing_tax_accounts_are_reported(self):
        self.company.accounts.filter(account_type="tax").update(account_type="other")
        with self.assertRaises(PostingError) as ctx:
            post_sales_vat(self.company, POSTING_DATE, Decimal("100"), voucher_id="INV-2")
        self.assertEqual(ctx.exception.code, "TAX_ACCOUNTS_MISSING")
