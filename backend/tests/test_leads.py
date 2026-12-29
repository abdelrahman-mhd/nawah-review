"""عملاء محتملون: إضافة مشفّرة، تصفية، وتحويل لعميل مرة واحدة."""
from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import Membership
from apps.parties.leads import LeadError, convert_to_party, create_lead, set_status
from apps.parties.models import Lead, Party

from .factories import make_company, make_user


class LeadTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة العملاء المحتملين")
        self.owner = make_user("leads-owner@example.com")
        Membership.objects.create(user=self.owner, company=self.company, role="owner")
        self.client.force_login(self.owner)
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

    def test_phone_is_encrypted_and_searchable(self):
        lead = create_lead(self.company, name="شركة النيل", phone="01012345678")
        lead.refresh_from_db()
        self.assertNotIn("01012345678", lead.phone_encrypted)
        self.assertEqual(lead.phone, "01012345678")
        self.assertTrue(lead.phone_hash)

    def test_name_is_required(self):
        with self.assertRaises(LeadError):
            create_lead(self.company, name="   ")

    def test_convert_creates_one_customer_party_and_links_back(self):
        lead = create_lead(self.company, name="مصنع الدلتا", phone="01098765432", email="a@example.com")
        party = convert_to_party(lead)
        lead.refresh_from_db()
        self.assertEqual(party.kind, "customer")
        self.assertEqual(party.name, "مصنع الدلتا")
        self.assertEqual(party.phone, "01098765432")
        self.assertEqual(lead.converted_party_id, party.id)
        self.assertEqual(lead.status, "won")

    def test_converting_twice_is_refused(self):
        lead = create_lead(self.company, name="عميل مكرر")
        convert_to_party(lead)
        with self.assertRaises(LeadError):
            convert_to_party(lead)
        self.assertEqual(Party.objects.filter(company=self.company, name="عميل مكرر").count(), 1)

    def test_convert_reuses_an_existing_party_with_the_same_name(self):
        existing = Party.objects.create(company=self.company, kind="customer", name="عميل قديم")
        lead = create_lead(self.company, name="عميل قديم")
        self.assertEqual(convert_to_party(lead).id, existing.id)

    def test_a_converted_lead_cannot_go_back(self):
        lead = create_lead(self.company, name="عميل تحوّل")
        convert_to_party(lead)
        with self.assertRaises(LeadError):
            set_status(lead, "lost")

    def test_screen_adds_a_lead_and_lists_it(self):
        response = self.client.post(reverse("lead_list"), {
            "action": "create", "name": "شركة المستقبل", "phone": "01111111111",
            "email": "f@example.com", "source": "referral", "notes": "متابعة الأسبوع الجاي",
        })
        self.assertEqual(response.status_code, 302)
        lead = Lead.objects.get(company=self.company)
        self.assertEqual(lead.source, "referral")
        page = self.client.get(reverse("lead_list"))
        self.assertContains(page, "شركة المستقبل")
        self.assertContains(page, "ترشيح")

    def test_screen_converts_and_filters(self):
        lead = create_lead(self.company, name="شركة التحويل")
        self.client.post(reverse("lead_list"), {"action": "convert", "id": lead.id})
        lead.refresh_from_db()
        self.assertEqual(lead.status, "won")
        self.assertTrue(Party.objects.filter(company=self.company, name="شركة التحويل").exists())
        won = self.client.get(reverse("lead_list"), {"s": "won"})
        self.assertContains(won, "شركة التحويل")
        new_only = self.client.get(reverse("lead_list"), {"s": "new"})
        self.assertNotContains(new_only, "شركة التحويل")

    def test_other_company_leads_are_invisible(self):
        other, _ = make_company("شركة أخرى")
        create_lead(other, name="عميل الشركة التانية")
        page = self.client.get(reverse("lead_list"))
        self.assertNotContains(page, "عميل الشركة التانية")

    def test_viewer_without_invoice_create_cannot_add(self):
        viewer = make_user("leads-viewer@example.com")
        Membership.objects.create(user=viewer, company=self.company, role="auditor")
        self.client.force_login(viewer)
        response = self.client.post(reverse("lead_list"), {"action": "create", "name": "مرفوض"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Lead.objects.filter(company=self.company, name="مرفوض").exists())
