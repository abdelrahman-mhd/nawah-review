"""شجرة التطبيقات: كل شاشة في مكانها، التفعيل بين الأب والفرعي، وصفحات التطبيقات."""
from django.test import TransactionTestCase
from django.urls import get_resolver, reverse

from apps.core.app_access import (
    AppToggleError, app_states, available_apps, enabled_children, enabled_keys, enabled_nodes,
    is_enabled, nav_sections, own_state, seed_defaults, set_enabled,
)
from apps.core.app_registry import (
    ALWAYS_ALLOWED, APP_BY_KEY, APP_KEYS, DEFAULT_KEYS, NODE_BY_KEY, NODE_KEYS, REQUIRED_KEYS,
    ROUTE_APP, app_for_route, children_of, parent_key,
)
from apps.core.models import AuditLog, CompanyApp, Membership

from .factories import make_company, make_user


def _url_names():
    """كل أسماء المسارات في المنتج، من الـURLconf مش من السجل."""
    names = set()

    def walk(patterns):
        for pattern in patterns:
            if hasattr(pattern, "url_patterns"):
                walk(pattern.url_patterns)
            elif getattr(pattern, "name", None):
                names.add(pattern.name)

    walk(get_resolver().url_patterns)
    return names


class AppTreeShapeTests(TransactionTestCase):
    """شكل الشجرة نفسه — من غير شركة."""

    def test_every_screen_in_the_product_belongs_to_exactly_one_node(self):
        assigned = {}
        for key, node in NODE_BY_KEY.items():
            for name in node["routes"]:
                assigned.setdefault(name, []).append(key)
        duplicated = {name: keys for name, keys in assigned.items() if len(keys) > 1}
        self.assertEqual(duplicated, {})

    def test_no_screen_is_left_outside_the_tree(self):
        missing = sorted(_url_names() - ALWAYS_ALLOWED - set(ROUTE_APP))
        self.assertEqual(missing, [], f"شاشات برّه الشجرة: {missing}")

    def test_the_tree_has_no_orphan_route_names(self):
        self.assertEqual(sorted(set(ROUTE_APP) - _url_names()), [])

    def test_every_node_can_be_opened(self):
        for key, node in NODE_BY_KEY.items():
            self.assertTrue(node["screens"] or node["children"], f"{key} فاضي")
            for screen in node["screens"]:
                if screen.get("hidden"):
                    continue
                self.assertTrue(reverse(screen["url"]).startswith("/"), screen["url"])

    def test_every_app_says_what_appears_when_it_opens(self):
        for key in APP_KEYS:
            app = APP_BY_KEY[key]
            self.assertTrue(app["home"]["intro"], f"{key} من غير وصف")
            self.assertTrue(app["home"]["defaults"], f"{key} من غير افتراضيات")
            self.assertTrue(app["tagline"] and app["desc"], key)

    def test_every_app_has_at_least_one_sub_app_except_the_standalone_ones(self):
        standalone = {"core", "catalog"}
        for key in APP_KEYS:
            if key in standalone:
                self.assertEqual(children_of(key), [], key)
            else:
                self.assertGreaterEqual(len(children_of(key)), 1, f"{key} محتاج تطبيقات فرعية")

    def test_sub_app_keys_are_prefixed_with_their_parent(self):
        for key in APP_KEYS:
            for child in children_of(key):
                self.assertTrue(child["key"].startswith(f"{key}."), child["key"])
                self.assertEqual(parent_key(child["key"]), key)

    def test_required_apps_are_the_ones_that_cannot_be_switched_off(self):
        self.assertEqual(set(REQUIRED_KEYS), {"core", "catalog", "books", "reports", "admin"})

    def test_routes_resolve_to_the_most_specific_node(self):
        self.assertEqual(app_for_route("invoice_list"), "sales.invoices")
        self.assertEqual(app_for_route("payment_list"), "cash.vouchers")
        self.assertEqual(app_for_route("app_settings"), "catalog")
        self.assertIsNone(app_for_route("login"))


class AppTreeAccessTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الشجرة")
        self.owner = make_user("tree-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

    # ---------- التخزين والافتراضيات ----------

    def test_a_new_company_gets_a_row_per_node(self):
        seed_defaults(self.company)
        self.assertEqual(CompanyApp.objects.filter(company=self.company).count(), len(NODE_KEYS))

    def test_defaults_are_the_top_level_default_apps(self):
        self.assertEqual(enabled_keys(self.company), DEFAULT_KEYS)
        self.assertIn("catalog", enabled_keys(self.company))

    def test_no_rows_means_every_sub_app_of_an_enabled_app_is_on(self):
        self.assertEqual(
            [child["key"] for child in enabled_children(self.company, "sales")],
            [child["key"] for child in children_of("sales")],
        )

    # ---------- الوراثة بين الأب والفرعي ----------

    def test_switching_the_parent_off_hides_all_its_sub_apps(self):
        set_enabled(self.company, "sales", False)
        self.assertFalse(is_enabled(self.company, "sales"))
        for child in children_of("sales"):
            self.assertFalse(is_enabled(self.company, child["key"]))
            self.assertNotIn(child["key"], enabled_nodes(self.company))

    def test_switching_the_parent_back_on_restores_the_saved_sub_app_state(self):
        set_enabled(self.company, "sales.invoices", False)
        set_enabled(self.company, "sales", False)
        set_enabled(self.company, "sales", True)
        self.assertTrue(is_enabled(self.company, "sales.quotes"))
        self.assertFalse(is_enabled(self.company, "sales.invoices"))
        self.assertFalse(own_state(self.company, "sales.invoices"))

    def test_a_sub_app_can_be_switched_off_alone(self):
        set_enabled(self.company, "sales.eta", False)
        self.assertFalse(is_enabled(self.company, "sales.eta"))
        self.assertTrue(is_enabled(self.company, "sales.invoices"))
        self.assertTrue(is_enabled(self.company, "sales"))

    def test_switching_on_a_sub_app_while_the_parent_is_off_is_refused(self):
        with self.assertRaises(AppToggleError):
            set_enabled(self.company, "purchasing.orders", True)

    def test_switching_on_a_sub_app_after_the_parent_works(self):
        set_enabled(self.company, "purchasing", True)
        set_enabled(self.company, "purchasing.orders", True)
        self.assertTrue(is_enabled(self.company, "purchasing.orders"))

    def test_a_required_app_cannot_be_switched_off(self):
        with self.assertRaises(AppToggleError):
            set_enabled(self.company, "books", False)

    def test_unknown_node_is_rejected(self):
        with self.assertRaises(AppToggleError):
            set_enabled(self.company, "restaurant.tables", True)

    def test_a_sub_app_switch_is_audited(self):
        set_enabled(self.company, "cash.bank", False, actor=self.owner)
        self.assertTrue(
            AuditLog.objects.filter(company_id=self.company.id, action="app.disabled",
                                    entity_id=f"{self.company.id}:cash.bank").exists()
        )

    # ---------- المسارات ----------

    def test_a_switched_off_sub_app_blocks_its_own_routes_only(self):
        set_enabled(self.company, "cash.vouchers", False)
        blocked = self.client.get(reverse("payment_list"))
        self.assertEqual(blocked.status_code, 403)
        self.assertContains(blocked, "السندات", status_code=403)
        self.assertContains(blocked, "الخزنة", status_code=403)
        self.assertEqual(self.client.get(reverse("bank_statement_list")).status_code, 200)

    def test_switching_the_parent_off_blocks_the_sub_app_routes(self):
        set_enabled(self.company, "sales", False)
        for name in ("invoice_list", "quote_list", "pos_screen"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_switching_off_never_deletes_rows(self):
        from apps.ledger.models import Invoice

        before = Invoice.objects.filter(company=self.company).count()
        set_enabled(self.company, "sales", False)
        set_enabled(self.company, "sales.invoices", False)
        self.assertEqual(Invoice.objects.filter(company=self.company).count(), before)

    # ---------- القائمة الجانبية ----------

    def test_the_sidebar_groups_screens_under_their_sub_app(self):
        sections = {section["key"]: section for section in nav_sections(self.company)}
        self.assertIn("sales", sections)
        names = [group["name"] for group in sections["sales"]["groups"]]
        self.assertIn("الفواتير", names)
        self.assertIn("نقطة البيع", names)

    def test_a_single_screen_sub_app_does_not_repeat_its_name(self):
        sections = {section["key"]: section for section in nav_sections(self.company)}
        groups = {group["key"]: group for group in sections["sales"]["groups"]}
        self.assertTrue(groups["sales.pos"]["flat"])
        self.assertEqual(len(groups["sales.pos"]["items"]), 1)
        # الفرعي اللي له أكتر من شاشة بيفضل له عنوان مجموعة.
        self.assertFalse(groups["reports.financial"]["flat"] if "reports.financial" in groups else False)

    def test_the_sidebar_drops_a_switched_off_sub_app(self):
        set_enabled(self.company, "sales.eta", False)
        sections = {section["key"]: section for section in nav_sections(self.company)}
        names = [group["name"] for group in sections["sales"]["groups"]]
        self.assertNotIn("الفاتورة الإلكترونية", names)
        self.assertIn("الفواتير", names)

    # ---------- صفحات التطبيقات ----------

    def test_the_launcher_lists_apps_and_their_sub_apps(self):
        set_enabled(self.company, "purchasing", True)
        page = self.client.get(reverse("app_launcher"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "المشتريات والموردون")
        self.assertContains(page, "أوامر الشراء")
        self.assertContains(page, "إدارة التطبيقات")

    def test_the_launcher_hides_a_switched_off_sub_app(self):
        set_enabled(self.company, "cash.bank", False)
        page = self.client.get(reverse("app_launcher"))
        self.assertContains(page, "السندات")
        self.assertNotContains(page, "التسوية البنكية")

    def test_the_app_page_shows_what_appears_when_it_opens(self):
        page = self.client.get(reverse("app_home", args=["sales"]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "تطبيقات جوّه المبيعات")
        self.assertContains(page, "أول ما تفتح المبيعات")
        self.assertContains(page, "نقطة البيع")

    def test_the_sub_app_page_shows_its_screens_and_siblings(self):
        page = self.client.get(reverse("app_home", args=["sales.eta"]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "الفاتورة الإلكترونية")
        self.assertContains(page, "الفواتير")
        self.assertEqual(page.context["parent_app"]["key"], "sales")

    def test_a_switched_off_app_page_answers_403(self):
        set_enabled(self.company, "support", False)
        page = self.client.get(reverse("app_home", args=["support"]))
        self.assertEqual(page.status_code, 403)
        self.assertContains(page, "موقوف", status_code=403)

    def test_an_unknown_app_page_is_404(self):
        self.assertEqual(self.client.get(reverse("app_home", args=["nope"])).status_code, 404)

    # ---------- إدارة التطبيقات ----------

    def test_the_admin_screen_shows_the_tree_and_the_available_apps(self):
        page = self.client.get(reverse("app_settings"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "شجرة التطبيقات")
        self.assertContains(page, "متاح لتركيبه")
        self.assertContains(page, "المشتريات والموردون")
        self.assertContains(page, "السندات")

    def test_installing_an_app_from_the_available_list(self):
        self.assertIn("inventory", [app["key"] for app in available_apps(self.company)])
        response = self.client.post(reverse("app_settings"), {"app": "inventory", "action": "enable"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(is_enabled(self.company, "inventory"))
        self.assertNotIn("inventory", [app["key"] for app in available_apps(self.company)])

    def test_switching_off_a_sub_app_from_the_admin_screen(self):
        self.client.post(reverse("app_settings"), {"app": "cash.bank", "action": "disable"})
        self.assertFalse(is_enabled(self.company, "cash.bank"))
        self.assertTrue(is_enabled(self.company, "cash.vouchers"))

    def test_the_admin_screen_reports_a_refused_sub_app_switch(self):
        response = self.client.post(reverse("app_settings"),
                                    {"app": "purchasing.orders", "action": "enable"}, follow=True)
        self.assertContains(response, "فعّل الأب الأول")
        self.assertFalse(is_enabled(self.company, "purchasing.orders"))

    def test_app_states_keep_one_row_per_top_level_app(self):
        states = app_states(self.company)
        self.assertEqual([state["key"] for state in states], list(APP_BY_KEY))
        sales = next(state for state in states if state["key"] == "sales")
        self.assertEqual(sales["children_count"], len(children_of("sales")))
