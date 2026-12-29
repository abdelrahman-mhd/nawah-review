"""عروض الأسعار: صلاحية، تحويل لطلب، ومنع تحويل المنتهي (الخطة §٢٫٩)."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TransactionTestCase

from apps.ledger.models import SalesQuote
from apps.ledger.quotes import convert_to_order, create_quote, mark_expired_quotes
from apps.ledger.services import PostingError

from .factories import make_company

TODAY = date.today()
LINES = [
    {"description": "بند أ", "quantity": 2, "unit_price": 500},
    {"description": "بند ب", "quantity": 3, "unit_price": 200},
]


class SalesQuoteTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()

    def _quote(self, valid_until=None, quote_date=None):
        return create_quote(self.company, customer_name="عميل العرض", quote_date=quote_date or TODAY,
                            lines=LINES, valid_until=valid_until)

    # ١) العرض يُنشأ بصلاحية افتراضية ١٤ يومًا ومجموع صحيح
    def test_create_with_default_validity(self):
        quote = self._quote()
        self.assertEqual(quote.valid_until, TODAY + timedelta(days=14))
        self.assertEqual(quote.lines.count(), 2)
        self.assertEqual(quote.total, Decimal("1600.0000"))
        self.assertFalse(quote.is_expired)

    # ٢) عرض منتهي الصلاحية يظهر «منتهي» ولا يُحوَّل — معيار الإنجاز
    def test_expired_quote_shows_expired_and_cannot_convert(self):
        quote = self._quote(quote_date=TODAY - timedelta(days=30), valid_until=TODAY - timedelta(days=1))
        self.assertTrue(quote.is_expired)
        self.assertEqual(quote.display_status, "منتهي الصلاحية")
        with self.assertRaises(PostingError) as caught:
            convert_to_order(quote)
        self.assertEqual(caught.exception.code, "QUOTE_EXPIRED")
        quote.refresh_from_db()
        self.assertEqual(quote.status, "expired")
        self.assertIsNone(quote.order_id)

    # ٣) العرض الساري يتحول لطلب عميل بنفس البنود
    def test_convert_to_order(self):
        quote = self._quote(valid_until=TODAY + timedelta(days=7))
        order = convert_to_order(quote)
        quote.refresh_from_db()
        self.assertEqual(quote.status, "converted")
        self.assertEqual(quote.order_id, order.id)
        self.assertEqual(order.lines.count(), 2)
        self.assertEqual(order.total, quote.total)

    # ٤) التحويل مرتين مرفوض
    def test_convert_twice_is_refused(self):
        quote = self._quote()
        convert_to_order(quote)
        with self.assertRaises(PostingError) as caught:
            convert_to_order(quote)
        self.assertEqual(caught.exception.code, "QUOTE_ALREADY_CONVERTED")

    # ٥) صلاحية قبل تاريخ العرض مرفوضة
    def test_invalid_validity_is_refused(self):
        with self.assertRaises(PostingError):
            create_quote(self.company, customer_name="عميل", quote_date=TODAY, lines=LINES,
                         valid_until=TODAY - timedelta(days=3))

    # ٦) تحديث حالة المنتهي دفعةً واحدة
    def test_mark_expired_batch(self):
        old = self._quote(quote_date=TODAY - timedelta(days=30), valid_until=TODAY - timedelta(days=2))
        fresh = self._quote(valid_until=TODAY + timedelta(days=2))
        self.assertEqual(mark_expired_quotes(self.company), 1)
        old.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual(old.status, "expired")
        self.assertEqual(fresh.status, "draft")


class SalesQuotePageTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from apps.core.models import Membership
        from tests.factories import make_user

        self.company, _ = make_company()
        self.user = make_user("sq-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")

    # ٧) إنشاء عرض من الصفحة ثم تحويله لطلب
    def test_create_from_page_then_convert(self):
        response = self.client.post("/quotes/", {
            "customer_name": "عميل العرض", "quote_date_text": TODAY.strftime("%d/%m/%Y"),
            "valid_days": "30",
            "description[]": ["بند أ", "بند ب"], "quantity[]": ["2", "3"],
            "unit_price[]": ["500", "200"],
        })
        self.assertEqual(response.status_code, 302)
        quote = SalesQuote.objects.get(company=self.company)
        self.assertEqual(quote.lines.count(), 2)
        detail = self.client.get(f"/quotes/{quote.id}/")
        self.assertEqual(detail.status_code, 200)
        converted = self.client.post(f"/quotes/{quote.id}/convert/")
        self.assertEqual(converted.status_code, 302)
        quote.refresh_from_db()
        self.assertEqual(quote.status, "converted")

    # ٨) عرض منتهي: الصفحة تعرض «منتهي الصلاحية» ولا يوجد زر تحويل
    def test_expired_quote_page(self):
        quote = create_quote(self.company, customer_name="عميل قديم",
                             quote_date=TODAY - timedelta(days=30),
                             lines=LINES, valid_until=TODAY - timedelta(days=1))
        page = self.client.get(f"/quotes/{quote.id}/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "منتهي الصلاحية")
        self.assertNotContains(page, "تحويل لطلب")
