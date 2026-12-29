"""Tenant isolation: ORM filters plus PostgreSQL row-level security (V3.2 §6.2)."""
from datetime import date
from decimal import Decimal

from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase

from apps.ledger.models import GLEntry
from apps.ledger.services import GLLine, post_voucher, trial_balance

from .factories import cash_account, income_account, make_company

POSTING_DATE = date(2026, 12, 28)
RLS_ROLE = "nawah_rls_test"


class CompanyIsolationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company_a, chart_a = make_company("شركة أ")
        self.company_b, chart_b = make_company("شركة ب")
        for company, chart, amount in ((self.company_a, chart_a, "100"), (self.company_b, chart_b, "700")):
            post_voucher(
                company=company, voucher_type="Journal Entry", voucher_id="ISO",
                posting_date=POSTING_DATE,
                lines=[GLLine(account_id=cash_account(chart).id, debit=Decimal(amount)),
                       GLLine(account_id=income_account(chart).id, credit=Decimal(amount))],
            )

    def test_trial_balance_is_per_company(self):
        report_a = trial_balance(self.company_a)
        report_b = trial_balance(self.company_b)
        self.assertEqual(report_a["total_debit"], Decimal("100.0000"))
        self.assertEqual(report_b["total_debit"], Decimal("700.0000"))

    def test_rls_hides_other_companies_rows(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM pg_roles WHERE rolname = %s", [RLS_ROLE]
            )
            if cursor.fetchone() is None:
                try:
                    cursor.execute(f"CREATE ROLE {RLS_ROLE} NOLOGIN")
                except Exception:  # pragma: no cover - requires superuser
                    self.skipTest("cannot create the RLS test role in this database")
            cursor.execute(f"GRANT USAGE ON SCHEMA public TO {RLS_ROLE}")
            cursor.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {RLS_ROLE}")

        def visible_rows(company_ids):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(f"SET LOCAL ROLE {RLS_ROLE}")
                    cursor.execute("SELECT set_config('app.company_ids', %s, true)", [company_ids])
                    cursor.execute("SELECT count(*) FROM ledger_glentry")
                    count = cursor.fetchone()[0]
                    cursor.execute("RESET ROLE")
            return count

        self.assertEqual(visible_rows(str(self.company_a.id)), 2)
        self.assertEqual(visible_rows(str(self.company_b.id)), 2)
        self.assertEqual(visible_rows(f"{self.company_a.id},{self.company_b.id}"), 4)
        self.assertEqual(visible_rows(""), 0)
