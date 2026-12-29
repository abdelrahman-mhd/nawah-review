"""Customer credit limits block a sale that would exceed them."""
from datetime import date

from django.test import TransactionTestCase

from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.services import PostingError
from apps.parties.models import Party
from apps.parties.services import outstanding_for
from apps.ledger.payments import post_payment

from .factories import make_company

POSTING_DATE = date(2026, 12, 20)


class CreditLimitTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.customer = Party.objects.create(company=self.company, name="مؤسسة الدلتا",
                                             credit_limit="5000")

    def _invoice(self, amount):
        return create_invoice(
            self.company, customer_name=self.customer.name, party=self.customer,
            posting_date=POSTING_DATE,
            lines=[{"description": "توريد", "quantity": "1", "unit_price": amount}],
        )

    def test_sale_within_the_limit_posts(self):
        invoice = self._invoice("3000")  # 3420 with VAT
        posting = post_invoice(invoice)
        self.assertEqual(posting.entries.count(), 3)
        self.assertEqual(outstanding_for(self.customer), invoice.grand_total)

    def test_sale_above_the_limit_is_refused(self):
        post_invoice(self._invoice("3000"))
        second = self._invoice("3000")
        # الفحص يتحول لخطأ ترحيل برسالة عربية كي تعرضه الشاشة بدل أن تنهار بـ500
        with self.assertRaises(PostingError) as caught:
            post_invoice(second)
        self.assertEqual(caught.exception.code, "CREDIT_LIMIT_EXCEEDED")
        self.assertIn("المتاح", caught.exception.message)

    def test_payment_frees_the_limit(self):
        first = self._invoice("3000")
        post_invoice(first)
        post_payment(self.company, posting_date=POSTING_DATE, amount=first.grand_total,
                     party_name=self.customer.name, invoice=first)
        self.assertEqual(outstanding_for(self.customer), 0)
        second = self._invoice("3000")
        self.assertTrue(post_invoice(second))

    def test_party_without_a_limit_is_unrestricted(self):
        open_customer = Party.objects.create(company=self.company, name="عميل بلا حد")
        invoice = create_invoice(
            self.company, customer_name=open_customer.name, party=open_customer,
            posting_date=POSTING_DATE,
            lines=[{"description": "توريد", "quantity": "1", "unit_price": "90000"}],
        )
        self.assertTrue(post_invoice(invoice))
