"""لوحة المنصة: أدمن المنصة بيضيف تطبيقات للكتالوج من غير كود."""
from django.http import HttpResponse
from django.test import TransactionTestCase, override_settings
from django.urls import path, reverse

from apps.core import app_catalog
from apps.core.app_access import enabled_children, is_enabled, nav_sections, set_enabled
from apps.core.models import Membership, PlatformApp

from .factories import make_company, make_user


def _tables(request):
    return HttpResponse("tables ok")


def _noop(request, **kwargs):
    return HttpResponse("ok")


# URLconf صغير للاختبار: مسار مش مربوط بتطبيق من الكود، عشان نتأكد إن تطبيق
# أدمن المنصة بيحمي المسار بتاعه.
urlpatterns = [
    path("restaurant/tables/", _tables),
    path("apps/", _noop, name="app_launcher"),
    path("apps/<str:node_key>/", _noop, name="app_home"),
    path("", _noop, name="dashboard"),
    path("switch/<int:company_id>/", _noop, name="company_switch"),
    path("company/new/", _noop, name="company_create"),
    path("notifications/", _noop, name="notification_list"),
    path("security/mfa/", _noop, name="mfa_setup"),
    path("logout/", _noop, name="logout"),
    path("login/", _noop, name="login"),
]


class PlatformCatalogTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        app_catalog.invalidate()
        self.company, _ = make_company("شركة الكتالوج")
        self.owner = make_user("catalog-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.admin = make_user("platform-admin@example.com")
        self.admin.is_superuser = True
        self.admin.save()
        Membership.objects.create(user=self.admin, company=self.company, role="owner")
        self.client.force_login(self.admin)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

    def tearDown(self):
        PlatformApp.objects.all().delete()
        app_catalog.invalidate()

    def _add(self, follow=False, **overrides):
        payload = {
            "action": "save",
            "key": "restaurant",
            "name": "إدارة المطعم",
            "tagline": "طاولات ومطبخ",
            "desc": "إدارة تشغيل المطعم.",
            "icon": "store",
            "parent_key": "",
            "order": "100",
            "screens": "الطاولات | /restaurant/tables/",
            "defaults": "بيفتح على طاولات الفرع الحالي",
        }
        payload.update(overrides)
        return self.client.post(reverse("platform_apps"), payload, follow=follow)

    # ---------- الصلاحية ----------

    def test_a_normal_user_cannot_open_the_platform_board(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse("platform_apps")).status_code, 403)

    def test_the_platform_board_opens_for_the_admin(self):
        page = self.client.get(reverse("platform_apps"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "كتالوج التطبيقات")

    # ---------- الإضافة ----------

    def test_adding_an_app_puts_it_in_the_catalog(self):
        self._add()
        node = app_catalog.node("restaurant")
        self.assertIsNotNone(node)
        self.assertEqual(node["name"], "إدارة المطعم")
        self.assertEqual(node["screens"][0]["url"], "/restaurant/tables/")
        self.assertTrue(node["custom"])

    def test_a_new_app_shows_up_as_available_for_every_company(self):
        self._add()
        page = self.client.get(reverse("app_settings"))
        self.assertContains(page, "إدارة المطعم")
        self.assertFalse(is_enabled(self.company, "restaurant"))

    def test_a_company_enables_the_added_app_and_it_appears_in_the_launcher(self):
        self._add(follow=True)
        self.client.post(reverse("app_settings"), {"app": "restaurant", "action": "enable"})
        self.assertTrue(is_enabled(self.company, "restaurant"))
        page = self.client.get(reverse("app_launcher"))
        self.assertContains(page, "إدارة المطعم")
        sections = {section["key"] for section in nav_sections(self.company)}
        self.assertIn("restaurant", sections)

    def test_the_added_app_gets_a_page_with_its_screens_and_defaults(self):
        self._add(follow=True)
        set_enabled(self.company, "restaurant", True)
        page = self.client.get(reverse("app_home", args=["restaurant"]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "الطاولات")
        self.assertContains(page, "أول ما تفتح إدارة المطعم")

    # ---------- تطبيق فرعي جوه تطبيق من الكود ----------

    def test_an_added_sub_app_hangs_under_its_parent(self):
        self._add(key="sales.tables", name="نظام الطاولات", parent_key="sales",
                  screens="الطاولات | /restaurant/tables/", follow=True)
        self.assertIn("sales.tables", [child["key"] for child in app_catalog.children("sales")])
        set_enabled(self.company, "sales.tables", True)
        self.assertIn("sales.tables", [child["key"] for child in enabled_children(self.company, "sales")])
        page = self.client.get(reverse("app_launcher"))
        self.assertContains(page, "نظام الطاولات")

    def test_a_sub_app_of_a_switched_off_parent_stays_hidden(self):
        self._add(key="purchasing.tables", name="طاولات الموردين", parent_key="purchasing",
                  screens="الطاولات | /restaurant/tables/", follow=True)
        self.assertFalse(is_enabled(self.company, "purchasing.tables"))
        page = self.client.get(reverse("app_launcher"))
        self.assertNotContains(page, "طاولات الموردين")

    # ---------- حماية المسار ----------

    def test_the_added_app_owns_its_path(self):
        self._add()
        self.assertEqual(app_catalog.path_owner("/restaurant/tables/"), "restaurant")
        self.assertIsNone(app_catalog.path_owner("/sales/invoices/"))

    def test_the_path_is_blocked_when_the_app_is_off_and_open_when_on(self):
        self._add(follow=True)
        with override_settings(ROOT_URLCONF="tests.test_platform_apps"):
            blocked = self.client.get("/restaurant/tables/")
            self.assertEqual(blocked.status_code, 403)
            self.assertContains(blocked, "إدارة المطعم", status_code=403)
            set_enabled(self.company, "restaurant", True)
            self.assertEqual(self.client.get("/restaurant/tables/").status_code, 200)

    # ---------- الشيل ----------

    def test_deleting_an_app_removes_it_from_the_catalog(self):
        self._add()
        self.client.post(reverse("platform_apps"), {"key": "restaurant", "action": "delete"})
        self.assertIsNone(app_catalog.node("restaurant"))

    def test_hiding_an_app_keeps_the_row_but_drops_it_from_the_catalog(self):
        self._add()
        self.client.post(reverse("platform_apps"), {"key": "restaurant", "action": "hide"})
        self.assertIsNone(app_catalog.node("restaurant"))
        self.assertTrue(PlatformApp.objects.filter(key="restaurant").exists())

    def test_a_bad_key_is_refused(self):
        response = self._add(key="Restaurant Tables!", follow=True)
        self.assertContains(response, "المفتاح")
        self.assertIsNone(app_catalog.node("Restaurant Tables!"))

    def test_an_unknown_parent_is_refused(self):
        response = self._add(key="tables", parent_key="nowhere", follow=True)
        self.assertContains(response, "الأب مش موجود")
        self.assertIsNone(app_catalog.node("tables"))
