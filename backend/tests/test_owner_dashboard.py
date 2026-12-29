"""لوحة المالك: كل رقم على الكارت يطابق تقريره التفصيلي على نفس الفترة."""
import re
from datetime import date, timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import Membership
from apps.ledger.aging import aging
from apps.ledger.cashflow import cash_flow
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.payments import post_payment
from apps.ledger.reports import sales_report

from .factories import make_company, make_user

TODAY = date.today()
MONTH_START = date(TODAY.year, TODAY.month, 1)
MONTH_END = (MONTH_START + timedelta(days=32)).replace(day=1)
LAST_DAY = MONTH_END - timedelta(days=1)


def card(page, key):
    """The raw number the dashboard put on a card."""
    match = re.search(r'data-kpi="%s" data-value="([^"]+)"' % key, page.content.decode())
    assert match, f"card {key} not rendered"
    return Decimal(match.group(1))


def money(value):
    return f"{Decimal(value):,.2f}"


class OwnerDashboardReconciliationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة اللوحة")
        self.user = make_user("dash@example.com")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client.force_login(self.user)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

        self.invoice = create_invoice(self.company, customer_name="عميل اللوحة", posting_date=TODAY,
                                      lines=[{"description": "خدمة", "quantity": "1", "unit_price": "1000"}])
        post_invoice(self.invoice)
        post_payment(self.company, posting_date=TODAY, amount=Decimal("500"), invoice=self.invoice)

    def dashboard(self, period="month"):
        response = self.client.get(reverse("dashboard"), {"p": period})
        self.assertEqual(response.status_code, 200)
        return response

    def test_revenue_card_equals_the_sales_report(self):
        report = sales_report(self.company, date_from=MONTH_START, date_to=LAST_DAY)
        expected = Decimal(report["totals"]["gross"]) - Decimal(report["totals"]["returned"])
        page = self.dashboard()
        self.assertEqual(card(page, "revenue"), expected)
        sales_page = self.client.get(reverse("sales_report"),
                                     {"from_text": MONTH_START.strftime("%d/%m/%Y"),
                                      "to_text": LAST_DAY.strftime("%d/%m/%Y")})
        self.assertContains(sales_page, money(expected))

    def test_invoice_count_card_equals_the_sales_report(self):
        report = sales_report(self.company, date_from=MONTH_START, date_to=LAST_DAY)
        self.assertEqual(card(self.dashboard(), "invoices"), Decimal(report["totals"]["count"]))

    def test_receivables_card_equals_the_aging_report(self):
        expected = aging(self.company, as_of=TODAY)["total"]
        page = self.dashboard()
        self.assertEqual(card(page, "receivables"), expected)
        aging_page = self.client.get(reverse("aging_report"))
        self.assertContains(aging_page, money(expected))

    def test_cash_card_equals_the_cash_flow_report(self):
        expected = cash_flow(self.company, date_from=MONTH_START, date_to=LAST_DAY)["net_change"]
        page = self.dashboard()
        self.assertEqual(card(page, "cash"), expected)
        flow_page = self.client.get(reverse("cash_flow"),
                                    {"from_text": MONTH_START.strftime("%d/%m/%Y"),
                                     "to_text": LAST_DAY.strftime("%d/%m/%Y")})
        self.assertContains(flow_page, money(expected))

    def test_every_card_links_to_a_report_that_opens(self):
        page = self.dashboard()
        links = re.findall(r'<a class="k-link" href="([^"]+)"', page.content.decode())
        self.assertEqual(len(links), 4, "each of the four cards needs its report link")
        for url in links:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_cards_match_their_reports_for_other_periods(self):
        for period, start in (("quarter", date(TODAY.year, ((TODAY.month - 1) // 3) * 3 + 1, 1)),
                              ("year", date(TODAY.year, 1, 1))):
            report = sales_report(self.company, date_from=start, date_to=LAST_DAY)
            expected = Decimal(report["totals"]["gross"]) - Decimal(report["totals"]["returned"])
            self.assertEqual(card(self.dashboard(period), "revenue"), expected, period)

    def test_drafts_never_reach_the_revenue_card(self):
        create_invoice(self.company, customer_name="عميل مسودة", posting_date=TODAY,
                       lines=[{"description": "مسودة", "quantity": "1", "unit_price": "5000"}])
        report = sales_report(self.company, date_from=MONTH_START, date_to=LAST_DAY)
        expected = Decimal(report["totals"]["gross"]) - Decimal(report["totals"]["returned"])
        page = self.dashboard()
        self.assertEqual(card(page, "revenue"), expected)
        self.assertEqual(card(page, "invoices"), Decimal(report["totals"]["count"]))
        self.assertContains(page, "مسودة 1")

    def test_paid_invoice_leaves_the_receivables_card(self):
        invoice = create_invoice(self.company, customer_name="عميل سداد", posting_date=TODAY,
                                 lines=[{"description": "سداد كامل", "quantity": "1", "unit_price": "700"}])
        post_invoice(invoice)
        post_payment(self.company, posting_date=TODAY, amount=Decimal("798"), invoice=invoice)
        self.assertEqual(card(self.dashboard(), "receivables"), aging(self.company, as_of=TODAY)["total"])
