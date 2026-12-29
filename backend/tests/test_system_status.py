"""حالة النظام: قراءة فقط، وتحتاج صلاحية إعدادات، وتقرأ أرقامًا حقيقية."""
from datetime import date, timedelta

from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.models import AccountingPeriod, Membership, OutboxEvent
from apps.core.status import system_status

from .factories import make_company, make_user


class SystemStatusTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الحالة")
        self.owner = make_user("status-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

    def test_page_opens_for_the_owner(self):
        page = self.client.get(reverse("system_status"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "حالة النظام")
        self.assertContains(page, "قاعدة البيانات")

    def test_sales_role_is_refused(self):
        sales = make_user("status-sales@example.com")
        Membership.objects.create(user=sales, company=self.company, role="sales")
        self.client.force_login(sales)
        response = self.client.get(reverse("system_status"))
        self.assertEqual(response.status_code, 403)

    def test_database_and_migrations_are_reported(self):
        status = system_status(self.company)
        self.assertTrue(status["database"]["ok"])
        self.assertEqual(status["pending_migrations"], [])

    def test_outbox_backlog_is_counted_with_its_age(self):
        event = OutboxEvent.objects.create(company=self.company, event_type="test",
                                           entity_type="X", entity_id="1")
        OutboxEvent.objects.filter(id=event.id).update(created_at=timezone.now() - timedelta(minutes=7))
        status = system_status(self.company)
        self.assertEqual(status["outbox"]["pending"], 1)
        self.assertGreaterEqual(status["outbox"]["oldest_minutes"], 6)

    def test_periods_are_grouped_by_status(self):
        AccountingPeriod.objects.create(company=self.company, name="2026-01", status="open",
                                        start_date=date(2026, 1, 1), end_date=date(2026, 1, 31))
        AccountingPeriod.objects.create(company=self.company, name="2026-02", status="closed",
                                        start_date=date(2026, 2, 1), end_date=date(2026, 2, 28))
        status = system_status(self.company)
        self.assertEqual(status["periods"].get("open"), 1)
        self.assertEqual(status["periods"].get("closed"), 1)
