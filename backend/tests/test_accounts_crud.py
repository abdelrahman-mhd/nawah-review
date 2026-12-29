"""دليل الحسابات: إضافة، تعديل، أرشفة، وحماية الأرصدة."""
from datetime import date

from django.test import TransactionTestCase
from django.urls import reverse

from apps.accounts.models import Account
from apps.accounts.services import AccountError, archive_account, save_account
from apps.core.models import Membership
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import GLEntry

from .factories import make_company, make_user

TODAY = date(2026, 12, 29)


class AccountCrudTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الحسابات")
        self.owner = make_user("coa-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()
        self.root = Account.objects.create(company=self.company, code="9000", name_ar="أصول",
                                           root_type="asset", is_group=True)
        self.leaf = Account.objects.create(company=self.company, code="9001", name_ar="نقدية",
                                           root_type="asset", account_type="cash",
                                           parent=self.root)

    def _post(self, **overrides):
        payload = {"code": "9002", "name_ar": "بنك CIB", "root_type": "asset",
                   "account_type": "bank", "parent_id": self.root.id}
        payload.update(overrides)
        return self.client.post(reverse("account_create"), payload, follow=True)

    # ---------- الإضافة ----------

    def test_adding_an_account_under_a_group_sets_its_path(self):
        response = self._post()
        self.assertContains(response, "تم حفظ الحساب")
        account = Account.objects.get(company=self.company, code="9002")
        self.assertEqual(account.parent, self.root)
        self.assertEqual(account.path, "9000/9002/")
        self.assertEqual(account.depth, 1)

    def test_adding_a_top_level_account_works(self):
        self._post(code="9100", name_ar="أصول ثابتة", parent_id="")
        account = Account.objects.get(company=self.company, code="9100")
        self.assertIsNone(account.parent)
        self.assertEqual(account.path, "9100/")
        self.assertEqual(account.depth, 0)

    def test_a_duplicate_code_is_refused(self):
        response = self._post(code="9001", name_ar="مكرر")
        self.assertContains(response, "مستخدم في حساب تاني")
        self.assertEqual(Account.objects.filter(company=self.company, code="9001").count(), 1)

    def test_a_parent_that_is_not_a_group_is_refused(self):
        response = self._post(parent_id=self.leaf.id)
        self.assertContains(response, "لازم يكون مجموعة")

    def test_the_root_type_must_match_the_parent(self):
        response = self._post(root_type="expense")
        self.assertContains(response, "لازم يطابق نوع الأب")

    def test_a_non_numeric_code_is_refused(self):
        response = self._post(code="ABC")
        self.assertContains(response, "أرقام بس")

    # ---------- التعديل ----------

    def test_editing_the_code_rewrites_the_children_paths(self):
        child = Account.objects.create(company=self.company, code="900101", name_ar="خزنة الفرع",
                                       root_type="asset", parent=self.leaf)
        save_account(self.company, {"code": "9005", "name_ar": "نقدية وبنوك",
                                    "root_type": "asset", "account_type": "cash",
                                    "parent_id": self.root.id}, account=self.leaf)
        child.refresh_from_db()
        self.assertEqual(child.path, "9000/9005/900101/")

    def test_moving_an_account_under_another_group_rebuilds_the_path(self):
        other = Account.objects.create(company=self.company, code="9100", name_ar="أصول ثابتة",
                                       root_type="asset", is_group=True)
        save_account(self.company, {"code": "9001", "name_ar": "نقدية", "root_type": "asset",
                                    "parent_id": other.id}, account=self.leaf)
        self.leaf.refresh_from_db()
        self.assertEqual(self.leaf.path, "9100/9001/")

    def test_an_account_cannot_be_its_own_parent(self):
        with self.assertRaises(AccountError):
            save_account(self.company, {"code": "9001", "name_ar": "نقدية", "root_type": "asset",
                                        "parent_id": self.leaf.id}, account=self.leaf)

    def test_a_posted_account_keeps_its_root_type(self):
        invoice = create_invoice(self.company, customer_name="عميل", posting_date=TODAY,
                                 lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}])
        post_invoice(invoice)
        posted = GLEntry.objects.filter(company=self.company).first().account
        with self.assertRaises(AccountError):
            save_account(self.company, {"code": posted.code, "name_ar": posted.name_ar,
                                        "root_type": "expense"}, account=posted)

    def test_a_posted_account_cannot_become_a_group(self):
        invoice = create_invoice(self.company, customer_name="عميل", posting_date=TODAY,
                                 lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}])
        post_invoice(invoice)
        posted = GLEntry.objects.filter(company=self.company).first().account
        with self.assertRaises(AccountError):
            save_account(self.company, {"code": posted.code, "name_ar": posted.name_ar,
                                        "root_type": posted.root_type, "is_group": True},
                         account=posted)

    # ---------- الأرشفة ----------

    def test_archiving_a_leaf_hides_it_from_the_tree(self):
        response = self.client.post(reverse("account_archive", args=[self.leaf.id]), follow=True)
        self.assertContains(response, "تم أرشفة")
        self.leaf.refresh_from_db()
        self.assertIsNotNone(self.leaf.deleted_at)
        page = self.client.get(reverse("accounts_tree"))
        self.assertNotContains(page, "9001")

    def test_an_account_with_entries_cannot_be_archived(self):
        invoice = create_invoice(self.company, customer_name="عميل", posting_date=TODAY,
                                 lines=[{"description": "بند", "quantity": "1", "unit_price": "100"}])
        post_invoice(invoice)
        posted = GLEntry.objects.filter(company=self.company).first().account
        with self.assertRaises(AccountError):
            archive_account(posted)

    def test_a_group_with_children_cannot_be_archived(self):
        with self.assertRaises(AccountError):
            archive_account(self.root)

    # ---------- الصلاحيات والشاشات ----------

    def test_a_sales_user_cannot_open_the_account_form(self):
        sales = make_user("coa-sales@example.com")
        Membership.objects.create(user=sales, company=self.company, role="sales")
        self.client.force_login(sales)
        self.assertEqual(self.client.get(reverse("account_create")).status_code, 403)

    def test_the_tree_offers_the_new_account_button_and_the_totals(self):
        page = self.client.get(reverse("accounts_tree"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "حساب جديد")
        self.assertContains(page, "الإجمالي")
        self.assertEqual(page.context["total_debit"] - page.context["total_credit"],
                         page.context["total_balance"])
