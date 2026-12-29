"""تطبيقات بوصلة: التفعيل، الافتراضيات، حماية المسارات، والقائمة المفلترة."""
from datetime import date

from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.app_access import (
    AppToggleError, app_states, enabled_keys, is_enabled, seed_defaults, set_enabled,
)
from apps.core.app_registry import (
    APP_BY_KEY, DEFAULT_KEYS, NODE_BY_KEY, NODE_KEYS, REQUIRED_KEYS, app_for_route, children_of,
)
from apps.core.models import CompanyApp, Membership
from apps.ledger.invoicing import create_invoice
from apps.parties.models import Party

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class AppAccessTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة التطبيقات")
        self.owner = make_user("apps-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

    # ---------- الافتراضيات ----------

    def test_a_company_without_rows_gets_the_default_set(self):
        self.assertEqual(enabled_keys(self.company), DEFAULT_KEYS)
        self.assertIn("sales", enabled_keys(self.company))
        self.assertIn("purchasing", [k for k in APP_BY_KEY if k not in enabled_keys(self.company)])

    def test_required_apps_are_always_enabled(self):
        for key in REQUIRED_KEYS:
            self.assertTrue(is_enabled(self.company, key))
        self.assertEqual(set(REQUIRED_KEYS), {"core", "catalog", "books", "reports", "admin"})

    def test_seeding_writes_one_row_per_app(self):
        seed_defaults(self.company)
        self.assertEqual(CompanyApp.objects.filter(company=self.company).count(), len(NODE_KEYS))
        self.assertEqual(
            set(CompanyApp.objects.filter(company=self.company, enabled=True)
                .values_list("app_key", flat=True)),
            {key for key in NODE_KEYS if NODE_BY_KEY[key]["required"] or NODE_BY_KEY[key]["default"]},
        )

    # ---------- التفعيل والإيقاف ----------

    def test_disabling_and_enabling_an_optional_app(self):
        set_enabled(self.company, "purchasing", True)
        self.assertTrue(is_enabled(self.company, "purchasing"))
        set_enabled(self.company, "purchasing", False)
        self.assertFalse(is_enabled(self.company, "purchasing"))
        self.assertNotIn("purchasing", enabled_keys(self.company))

    def test_a_required_app_cannot_be_disabled(self):
        with self.assertRaises(AppToggleError):
            set_enabled(self.company, "books", False)
        self.assertTrue(is_enabled(self.company, "books"))

    def test_unknown_app_key_is_rejected(self):
        with self.assertRaises(AppToggleError):
            set_enabled(self.company, "manufacturing", False)

    def test_toggle_is_audited(self):
        set_enabled(self.company, "support", True, actor=self.owner)
        from apps.core.models import AuditLog

        self.assertTrue(
            AuditLog.objects.filter(company_id=self.company.id, action="app.enabled").exists()
        )

    # ---------- الشاشات ----------

    def test_launcher_lists_enabled_apps_only(self):
        set_enabled(self.company, "hr", True)
        set_enabled(self.company, "purchasing", False)
        page = self.client.get(reverse("app_launcher"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "الموارد البشرية")
        self.assertNotContains(page, "المشتريات والموردون")
        self.assertContains(page, "التطبيقات")

    def test_sidebar_hides_a_disabled_app(self):
        set_enabled(self.company, "support", False)
        page = self.client.get(reverse("dashboard"))
        self.assertNotContains(page, "تذاكر الدعم")

    def test_settings_screen_needs_settings_permission(self):
        sales = make_user("apps-sales@example.com")
        Membership.objects.create(user=sales, company=self.company, role="sales")
        self.client.force_login(sales)
        self.assertEqual(self.client.get(reverse("app_settings")).status_code, 403)

    def test_owner_toggles_from_the_settings_screen(self):
        page = self.client.get(reverse("app_settings"))
        self.assertEqual(page.status_code, 200)
        response = self.client.post(reverse("app_settings"), {"app": "support", "action": "enable"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(is_enabled(self.company, "support"))

    def test_settings_screen_refuses_disabling_a_required_app(self):
        response = self.client.post(reverse("app_settings"), {"app": "reports", "action": "disable"},
                                    follow=True)
        self.assertContains(response, "أساسي")
        self.assertTrue(is_enabled(self.company, "reports"))

    def test_every_app_has_a_state_row(self):
        states = app_states(self.company)
        self.assertEqual(len(states), len(APP_BY_KEY))
        self.assertEqual([s["key"] for s in states], list(APP_BY_KEY))


class AppRouteGuardTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الحماية")
        self.owner = make_user("guard@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        self.invoice = create_invoice(self.company, customer_name="عميل", posting_date=TODAY,
                                      lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}])

    def test_a_disabled_app_route_answers_with_a_clear_message_not_404(self):
        set_enabled(self.company, "sales", False)
        response = self.client.get(reverse("invoice_list"))
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "موقوف", status_code=403)
        self.assertContains(response, "المبيعات", status_code=403)

    def test_reactivating_restores_the_route_and_keeps_the_data(self):
        set_enabled(self.company, "sales", False)
        self.assertEqual(self.client.get(reverse("invoice_list")).status_code, 403)
        set_enabled(self.company, "sales", True)
        page = self.client.get(reverse("invoice_list"))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["invoices"].paginator.count, 1)

    def test_required_app_routes_never_block(self):
        self.assertEqual(self.client.get(reverse("journal_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("trial_balance")).status_code, 200)

    def test_always_allowed_routes_are_not_guarded(self):
        self.assertIsNone(app_for_route("login"))
        self.assertIsNone(app_for_route("company_switch"))
        set_enabled(self.company, "sales", False)
        self.assertEqual(self.client.get(reverse("company_create")).status_code, 200)

    def test_disabling_a_disabled_app_does_not_touch_rows(self):
        from apps.ledger.models import Invoice

        before = Invoice.objects.filter(company=self.company).count()
        set_enabled(self.company, "sales", False)
        self.assertEqual(Invoice.objects.filter(company=self.company).count(), before)


class SharedScreenTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الشاشات المشتركة")
        self.owner = make_user("shared@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        self.sale = create_invoice(self.company, customer_name="عميل بيع", posting_date=TODAY,
                                   lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}])
        self.bill = create_invoice(self.company, customer_name="مورد شراء", posting_date=TODAY,
                                   kind="purchase",
                                   lines=[{"description": "بند", "quantity": "1", "unit_price": "200"}])
        Party.objects.create(company=self.company, kind="customer", name="عميل تجريبي")
        Party.objects.create(company=self.company, kind="supplier", name="مورد تجريبي")

    def test_sales_entry_defaults_to_sales_invoices(self):
        set_enabled(self.company, "purchasing", True)
        page = self.client.get(reverse("sales_invoice_list"))
        self.assertEqual(page.status_code, 200)
        self.assertEqual([inv.kind for inv in page.context["invoices"]], ["sales"])

    def test_purchases_entry_defaults_to_purchase_bills(self):
        set_enabled(self.company, "purchasing", True)
        page = self.client.get(reverse("purchase_bill_list"))
        self.assertEqual(page.status_code, 200)
        self.assertEqual([inv.kind for inv in page.context["invoices"]], ["purchase"])

    def test_purchases_entry_is_blocked_when_purchasing_is_off(self):
        response = self.client.get(reverse("purchase_bill_list"))
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "المشتريات", status_code=403)

    def test_supplier_list_shows_suppliers_only(self):
        set_enabled(self.company, "purchasing", True)
        page = self.client.get(reverse("supplier_list"))
        self.assertEqual(page.status_code, 200)
        names = [row["party"].name for row in page.context["rows"]]
        self.assertIn("مورد تجريبي", names)
        self.assertNotIn("عميل تجريبي", names)
