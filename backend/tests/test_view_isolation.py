"""One user must never see or act on another user's company through the web."""
from datetime import date

from django.test import TestCase
from django.urls import reverse

from apps.core.models import Company, Membership
from apps.ledger.invoicing import create_invoice
from apps.ledger.models import Invoice

from .factories import make_user


class ViewIsolationTests(TestCase):
    def setUp(self):
        self.owner = make_user("owner@example.com")
        self.stranger = make_user("stranger@example.com")
        self.client.force_login(self.owner)
        self.client.post(reverse("company_create"), {"name_ar": "شركة المالك"})
        self.company = Company.objects.get(name_ar="شركة المالك")
        self.invoice = create_invoice(
            self.company, customer_name="عميل", posting_date=date(2026, 12, 20),
            lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}],
        )

    def test_stranger_gets_their_own_onboarding_not_the_owner_dashboard(self):
        self.client.force_login(self.stranger)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("company_create"))

    def test_stranger_cannot_post_or_return_the_owners_invoice(self):
        self.client.force_login(self.stranger)
        self.client.post(reverse("company_create"), {"name_ar": "شركة الغريب"})
        for url in (reverse("invoice_post", args=[self.invoice.id]),
                    reverse("invoice_return", args=[self.invoice.id])):
            response = self.client.post(url)
            self.assertEqual(response.status_code, 404)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, "draft")

    def test_stranger_cannot_reach_the_owners_statement(self):
        account = self.company.accounts.filter(is_group=False).first()
        self.client.force_login(self.stranger)
        self.client.post(reverse("company_create"), {"name_ar": "شركة الغريب ٢"})
        response = self.client.get(reverse("account_statement", args=[account.id]))
        self.assertEqual(response.status_code, 404)

    def test_membership_is_the_only_way_in(self):
        self.client.force_login(self.stranger)
        response = self.client.get(reverse("invoice_list"))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Membership.objects.filter(user=self.stranger, company=self.company).exists())
