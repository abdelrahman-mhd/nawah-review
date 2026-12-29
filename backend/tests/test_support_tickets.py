"""تذاكر الدعم: ترقيم، مسار حالات، ملاحظات، وعزل بين الشركات."""
from django.test import TransactionTestCase
from django.urls import reverse

from apps.core.models import Membership
from apps.support.models import Ticket
from apps.support.services import TicketError, add_note, create_ticket, set_status

from .factories import make_company, make_user, enable_apps


class SupportTicketTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الدعم")
        self.user = make_user("support@example.com")
        Membership.objects.create(user=self.user, company=self.company, role="accountant")
        self.client.force_login(self.user)
        enable_apps(self.company, 'support')
        session = self.client.session
        session["company_id"] = self.company.id
        session.save()

    def test_numbers_run_per_company(self):
        first = create_ticket(self.company, subject="الأولى")
        second = create_ticket(self.company, subject="التانية")
        other, _ = make_company("شركة تانية")
        elsewhere = create_ticket(other, subject="برّه")
        self.assertEqual((first.ref, second.ref, elsewhere.ref), ("T-0001", "T-0002", "T-0001"))

    def test_subject_is_required(self):
        with self.assertRaises(TicketError):
            create_ticket(self.company, subject="  ")

    def test_opening_body_becomes_the_first_note(self):
        ticket = create_ticket(self.company, subject="مشكلة", body="الطابعة لا تعمل", author=self.user)
        self.assertEqual(ticket.notes.count(), 1)
        self.assertEqual(ticket.notes.first().author, self.user)

    def test_status_follows_the_allowed_path(self):
        ticket = create_ticket(self.company, subject="مسار")
        set_status(ticket, "in_progress", actor=self.user)
        set_status(ticket, "resolved", actor=self.user)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, "resolved")
        self.assertIsNotNone(ticket.resolved_at)
        set_status(ticket, "closed", actor=self.user)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, "closed")

    def test_skipping_steps_is_refused(self):
        """لا تُقفز تذكرة إلى «تم الحل» من غير معالجة، لكن الإغلاق المباشر مسموح."""
        ticket = create_ticket(self.company, subject="قفز")
        with self.assertRaises(TicketError):
            set_status(ticket, "resolved")
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, "open")
        set_status(ticket, "closed")
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, "closed")

    def test_every_status_change_is_recorded(self):
        ticket = create_ticket(self.company, subject="سجل")
        set_status(ticket, "in_progress", actor=self.user, note="بدأنا")
        self.assertEqual(ticket.notes.filter(kind="status").count(), 1)
        self.assertEqual(ticket.notes.last().body, "بدأنا")

    def test_closed_ticket_takes_no_notes(self):
        ticket = create_ticket(self.company, subject="مغلقة")
        set_status(ticket, "in_progress")
        set_status(ticket, "resolved")
        set_status(ticket, "closed")
        with self.assertRaises(TicketError):
            add_note(ticket, "ملاحظة متأخرة")

    def test_screen_opens_a_ticket_and_shows_it(self):
        response = self.client.post(reverse("ticket_list"), {
            "subject": "العميل مش قادر يطبع", "customer_name": "مخبز السنابل",
            "channel": "whatsapp", "priority": "high", "body": "الطابعة بتقطع",
        })
        self.assertEqual(response.status_code, 302)
        ticket = Ticket.objects.get(company=self.company)
        self.assertEqual(ticket.priority, "high")
        page = self.client.get(reverse("ticket_list"))
        self.assertContains(page, "العميل مش قادر يطبع")
        detail = self.client.get(reverse("ticket_detail", args=[ticket.id]))
        self.assertContains(detail, "الطابعة بتقطع")
        self.assertContains(detail, "قيد المعالجة")

    def test_detail_changes_status_and_adds_notes(self):
        ticket = create_ticket(self.company, subject="تفاصيل")
        self.client.post(reverse("ticket_detail", args=[ticket.id]),
                         {"action": "status", "status": "in_progress"})
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, "in_progress")
        self.client.post(reverse("ticket_detail", args=[ticket.id]),
                         {"action": "note", "body": "اتصلنا بالعميل"})
        self.assertTrue(ticket.notes.filter(body="اتصلنا بالعميل").exists())

    def test_other_company_ticket_is_not_reachable(self):
        other, _ = make_company("شركة منعزلة")
        foreign = create_ticket(other, subject="تذكرة تانية")
        response = self.client.get(reverse("ticket_detail", args=[foreign.id]))
        self.assertEqual(response.status_code, 404)
