"""السنة المالية: إنشاؤها، السنة القادمة، الإقفال السنوي، ومنع الترحيل بلا فترة."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import AccountingPeriod, FiscalYear, Membership
from apps.core.permissions import PermissionDenied
from apps.ledger import fiscal
from apps.ledger.services import GLLine, PostingError, post_voucher

from .factories import expense_account, income_account, make_company, make_user


class FiscalYearTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, self.chart = make_company("شركة السنوات")
        self.company.fiscal_year_start_month = 7
        self.company.save(update_fields=["fiscal_year_start_month"])
        self.owner = make_user("fy-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        self.cash = self.chart["110101"]
        self.income = income_account(self.chart)
        self.expense = expense_account(self.chart)

    def _entry(self, posting_date, amount="1000"):
        return post_voucher(
            company=self.company, voucher_type="Journal Entry", voucher_id=f"T-{posting_date}",
            posting_date=posting_date,
            lines=[GLLine(account_id=self.cash.id, debit=Decimal(amount)),
                   GLLine(account_id=self.income.id, credit=Decimal(amount))],
            actor=self.owner,
        )

    # ---------- الإنشاء ----------

    def test_a_new_year_starts_in_the_company_start_month_and_has_twelve_periods(self):
        year = fiscal.create_year(self.company, 2027, actor=self.owner)
        self.assertEqual(year.start_date, date(2027, 7, 1))
        self.assertEqual(year.end_date, date(2028, 6, 30))
        periods = AccountingPeriod.objects.filter(
            company=self.company, start_date__gte=year.start_date, end_date__lte=year.end_date
        ).order_by("start_date")
        self.assertEqual(periods.count(), 12)
        self.assertEqual(periods.first().name, "2027-07")
        self.assertEqual(periods.last().end_date, date(2028, 6, 30))

    def test_the_next_year_is_computed_from_the_latest_one(self):
        self.assertEqual(fiscal.next_start_year(self.company), 2027)
        year = fiscal.create_next_year(self.company, actor=self.owner)
        self.assertEqual(year.start_date, date(2027, 7, 1))

    def test_an_overlapping_year_is_refused(self):
        fiscal.create_year(self.company, 2027, actor=self.owner)
        with self.assertRaises(fiscal.FiscalError):
            fiscal.create_year(self.company, 2027, actor=self.owner)

    # ---------- الترحيل ----------

    def test_posting_in_the_new_year_fails_before_it_is_created(self):
        with self.assertRaises(PostingError) as caught:
            self._entry(date(2027, 8, 5))
        self.assertEqual(caught.exception.code, "NO_FISCAL_YEAR")

    def test_posting_in_the_new_year_works_after_creating_it(self):
        fiscal.create_next_year(self.company, actor=self.owner)
        posting = self._entry(date(2027, 8, 5))
        self.assertEqual(posting.posting_date, date(2027, 8, 5))

    def test_a_date_outside_every_period_is_refused_with_a_clear_code(self):
        fiscal.create_year(self.company, 2027, actor=self.owner)
        with self.assertRaises(PostingError) as caught:
            self._entry(date(2029, 3, 5))
        self.assertIn(caught.exception.code, {"NO_FISCAL_YEAR", "NO_PERIOD"})

    # ---------- الإقفال ----------

    def test_closing_the_year_posts_the_entry_and_locks_its_periods(self):
        fiscal.create_year(self.company, 2027, actor=self.owner)
        self._entry(date(2027, 8, 5))
        year = FiscalYear.objects.get(company=self.company, name="2027/2028")
        preview = fiscal.close_preview(self.company, year)
        self.assertFalse(preview["already_closed"])
        self.assertEqual(Decimal(preview["net"]), Decimal("1000"))

        fiscal.close_year(self.company, year, actor=self.owner)
        year.refresh_from_db()
        self.assertTrue(fiscal.year_is_closed(self.company, year))
        locked = AccountingPeriod.objects.filter(
            company=self.company, start_date__gte=year.start_date, status="hard_closed"
        )
        self.assertEqual(locked.count(), 12)
        with self.assertRaises(PostingError) as caught:
            self._entry(date(2027, 9, 5))
        self.assertEqual(caught.exception.code, "PERIOD_CLOSED")

    def test_closing_twice_is_refused(self):
        fiscal.create_year(self.company, 2027, actor=self.owner)
        self._entry(date(2027, 8, 5))
        year = FiscalYear.objects.get(company=self.company, name="2027/2028")
        fiscal.close_year(self.company, year, actor=self.owner)
        with self.assertRaises(fiscal.FiscalError):
            fiscal.close_year(self.company, year, actor=self.owner)

    # ---------- الصلاحيات ----------

    def test_a_sales_member_cannot_create_or_close_a_year(self):
        sales = make_user("fy-sales@example.com")
        Membership.objects.create(user=sales, company=self.company, role="sales")
        with self.assertRaises(PermissionDenied):
            fiscal.create_year(self.company, 2027, actor=sales)
        year = fiscal.create_year(self.company, 2027, actor=self.owner)
        with self.assertRaises(PermissionDenied):
            fiscal.close_year(self.company, year, actor=sales)

    # ---------- الشاشة ----------

    def test_the_periods_screen_offers_the_next_year_button(self):
        page = self.client.get(reverse("periods"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "إنشاء سنة")

    def test_posting_the_create_button_makes_the_year(self):
        response = self.client.post(reverse("fiscal_year_create"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(FiscalYear.objects.filter(company=self.company, name="2027/2028").exists())

    def test_posting_the_close_button_closes_the_year(self):
        fiscal.create_year(self.company, 2027, actor=self.owner)
        self._entry(date(2027, 8, 5))
        year = FiscalYear.objects.get(company=self.company, name="2027/2028")
        response = self.client.post(reverse("fiscal_year_close", args=[year.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(fiscal.year_is_closed(self.company, year))
