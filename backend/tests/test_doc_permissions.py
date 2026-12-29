"""صلاحيات المستندات: جدول الفروق لكل شركة، والفحص في الخدمات نفسها."""
from datetime import date
from decimal import Decimal

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import DocumentPermission, Membership
from apps.core.permissions import PermissionDenied, has_permission, permissions_for
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import Invoice

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class DocumentPermissionTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الصلاحيات")
        self.owner = make_user("perm-owner@example.com")
        self.sales = make_user("perm-sales@example.com")
        self.accountant = make_user("perm-acc@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        Membership.objects.create(user=self.sales, company=self.company, role="sales")
        Membership.objects.create(user=self.accountant, company=self.company, role="accountant")

    def _draft(self):
        return create_invoice(self.company, customer_name="عميل", posting_date=TODAY,
                              lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}])

    def test_defaults_are_the_factory_matrix(self):
        self.assertTrue(has_permission(self.sales, self.company, "invoice.create"))
        self.assertFalse(has_permission(self.sales, self.company, "invoice.post"))

    def test_override_grants_a_permission_in_the_service_layer(self):
        DocumentPermission.objects.create(company=self.company, role="sales",
                                          permission="invoice.post", allowed=True)
        invoice = self._draft()
        post_invoice(invoice, actor=self.sales)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "posted")

    def test_override_revokes_a_permission_in_the_service_layer(self):
        DocumentPermission.objects.create(company=self.company, role="accountant",
                                          permission="invoice.post", allowed=False)
        invoice = self._draft()
        with self.assertRaises(PermissionDenied):
            post_invoice(invoice, actor=self.accountant)

    def test_owner_cannot_be_locked_out(self):
        DocumentPermission.objects.create(company=self.company, role="owner",
                                          permission="invoice.post", allowed=False)
        self.assertTrue(has_permission(self.owner, self.company, "invoice.post"))

    def test_overrides_do_not_leak_between_companies(self):
        other, _ = make_company("شركة تانية")
        Membership.objects.create(user=self.sales, company=other, role="sales")
        DocumentPermission.objects.create(company=self.company, role="sales",
                                          permission="invoice.post", allowed=True)
        self.assertFalse(has_permission(self.sales, other, "invoice.post"))

    def test_screen_saves_only_the_differences(self):
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        page = self.client.get(reverse("document_permissions"))
        self.assertEqual(page.status_code, 200)
        # the screen posts every checkbox: the defaults plus invoice.post for sales,
        # and the accountant losing journal.post.
        from apps.core.permissions import DOCUMENT_PERMISSIONS, default_permissions
        form = {"roles": ["sales", "accountant"]}
        for role in ("sales", "accountant"):
            for permission, _title in DOCUMENT_PERMISSIONS:
                form[f"{role}:{permission}"] = "on" if permission in default_permissions(role) else ""
        form["sales:invoice.post"] = "on"
        form["accountant:journal.post"] = ""
        response = self.client.post(reverse("document_permissions"), form)
        self.assertEqual(response.status_code, 302)
        rows = {(r.role, r.permission): r.allowed
                for r in DocumentPermission.objects.filter(company=self.company)}
        self.assertEqual(rows, {("sales", "invoice.post"): True,
                                ("accountant", "journal.post"): False})
        self.assertTrue(has_permission(self.sales, self.company, "invoice.post"))
        self.assertFalse(has_permission(self.accountant, self.company, "journal.post"))

    def test_screen_needs_settings_permission(self):
        self.client.force_login(self.sales)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        response = self.client.get(reverse("document_permissions"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(DocumentPermission.objects.count(), 0)
