"""المهمة ١٢: تصنيفات الأصناف الشجرية وتصفية المخزون بها."""
from decimal import Decimal

from django.test import TransactionTestCase

from apps.core.models import Membership
from apps.ledger.services import PostingError
from apps.stock.groups import (create_group, descendant_ids, filter_items, set_item_group,
                               set_parent, tree)
from apps.stock.models import Item, ItemGroup

from .factories import make_company, make_user


class ItemGroupTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company()
        self.other, _ = make_company("شركة أخرى")
        self.raw = create_group(self.company, name="مواد خام")
        self.paper = create_group(self.company, name="ورق", parent=self.raw)
        self.a4 = create_group(self.company, name="A4", parent=self.paper)
        self.pens = create_group(self.company, name="أدوات كتابية")

    def _item(self, code, group=None, company=None):
        return Item.objects.create(company=company or self.company, code=code, name=f"صنف {code}",
                                   group=group)

    def test_tree_is_ordered_parents_first_with_depth(self):
        flat = [(g.name, depth) for g, depth in tree(self.company)]
        self.assertEqual(flat[0], ("أدوات كتابية", 0))
        self.assertIn(("مواد خام", 0), flat)
        self.assertIn(("ورق", 1), flat)
        self.assertIn(("A4", 2), flat)

    def test_duplicate_name_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            create_group(self.company, name=" مواد   خام ")
        self.assertEqual(ctx.exception.code, "GROUP_NAME_TAKEN")

    def test_empty_name_is_refused(self):
        with self.assertRaises(PostingError) as ctx:
            create_group(self.company, name="   ")
        self.assertEqual(ctx.exception.code, "GROUP_NAME_REQUIRED")

    def test_group_cannot_become_its_own_descendant(self):
        with self.assertRaises(PostingError) as ctx:
            set_parent(self.raw, self.a4)
        self.assertEqual(ctx.exception.code, "GROUP_CYCLE")
        with self.assertRaises(PostingError) as ctx:
            set_parent(self.raw, self.raw)
        self.assertEqual(ctx.exception.code, "GROUP_CYCLE")

    def test_descendants_include_the_whole_branch(self):
        ids = set(descendant_ids(self.raw))
        self.assertEqual(ids, {self.raw.id, self.paper.id, self.a4.id})

    def test_filtering_by_parent_returns_child_items(self):
        self._item("P-1", group=self.paper)
        self._item("A-1", group=self.a4)
        self._item("X-1", group=self.pens)
        items = filter_items(Item.objects.filter(company=self.company), group_id=self.raw.id,
                            company=self.company)
        self.assertEqual(sorted(items.values_list("code", flat=True)), ["A-1", "P-1"])

    def test_filtering_uncategorized(self):
        self._item("P-2", group=self.paper)
        self._item("N-1")
        items = filter_items(Item.objects.filter(company=self.company), group_id="none",
                            company=self.company)
        self.assertEqual(list(items.values_list("code", flat=True)), ["N-1"])

    def test_item_cannot_take_another_companys_group(self):
        foreign = create_group(self.other, name="تصنيف خارجي")
        item = self._item("Z-1")
        with self.assertRaises(PostingError) as ctx:
            set_item_group(item, foreign)
        self.assertEqual(ctx.exception.code, "GROUP_OTHER_COMPANY")
        item.refresh_from_db()
        self.assertIsNone(item.group)

    def test_filtering_by_foreign_group_is_refused(self):
        foreign = create_group(self.other, name="تصنيف بعيد")
        with self.assertRaises(PostingError) as ctx:
            filter_items(Item.objects.filter(company=self.company), group_id=foreign.id,
                         company=self.company)
        self.assertEqual(ctx.exception.code, "GROUP_NOT_FOUND")


class ItemGroupPagesTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from django.test import Client

        self.company, _ = make_company()
        self.user = make_user("ig-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client = Client(SERVER_NAME="localhost")
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")
        # تصنيفات الأصناف تبع تطبيق المخزون، وهو اختياري ومقفول افتراضيًا.
        from apps.core.app_access import set_enabled

        set_enabled(self.company, "inventory", True)

    def test_groups_page_creates_a_child_group(self):
        self.assertEqual(self.client.get("/settings/item-groups/").status_code, 200)
        self.client.post("/settings/item-groups/", {"name": "مواد خام"})
        parent = ItemGroup.objects.get(company=self.company, name="مواد خام")
        self.client.post("/settings/item-groups/", {"name": "ورق", "parent": str(parent.id)})
        child = ItemGroup.objects.get(company=self.company, name="ورق")
        self.assertEqual(child.parent_id, parent.id)

    def test_assign_group_from_stock_page_then_filter(self):
        group = create_group(self.company, name="أدوات")
        item = Item.objects.create(company=self.company, code="S-1", name="مقص",
                                   qty_on_hand=Decimal("4"), valuation_rate=Decimal("25"))
        self.client.post(f"/stock/{item.id}/group/", {"group": str(group.id)})
        item.refresh_from_db()
        self.assertEqual(item.group_id, group.id)

        filtered = self.client.get(f"/stock/?group={group.id}")
        self.assertEqual(filtered.status_code, 200)
        self.assertContains(filtered, "مقص")
        other = self.client.get("/stock/?group=none")
        self.assertNotContains(other, "مقص")
