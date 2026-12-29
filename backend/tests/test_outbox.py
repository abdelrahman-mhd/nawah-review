"""معالج صندوق الصادر: معالجة، فشل بمهلة أسّية، حد أقصى، وتخطّي بلا معالج."""
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TransactionTestCase
from django.utils import timezone

from apps.core.models import OutboxEvent, OutboxEvent as Event
from apps.core.outbox import HANDLERS, register

from .factories import make_company


class OutboxWorkerTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.company, _ = make_company("شركة الصادر")
        self.saved = dict(HANDLERS)
        HANDLERS.clear()
        self.calls = []

    def tearDown(self):
        HANDLERS.clear()
        HANDLERS.update(self.saved)

    def event(self, event_type="posting.committed", **extra):
        return Event.objects.create(company=self.company, event_type=event_type,
                                    entity_type="Invoice", entity_id="1", **extra)

    def run_command(self, **options):
        out = StringIO()
        call_command("send_outbox", stdout=out, **options)
        return out.getvalue()

    def test_a_registered_handler_processes_the_event(self):
        @register("posting.committed")
        def handle(event):
            self.calls.append(event.id)

        event = self.event()
        self.run_command()
        event.refresh_from_db()
        self.assertEqual(self.calls, [event.id])
        self.assertIsNotNone(event.processed_at)
        self.assertEqual(event.last_error, "")

    def test_processed_events_are_never_reprocessed(self):
        @register("posting.committed")
        def handle(event):
            self.calls.append(event.id)

        self.event()
        self.run_command()
        self.run_command()
        self.assertEqual(len(self.calls), 1)

    def test_failure_is_recorded_with_an_exponential_backoff(self):
        @register("posting.committed")
        def handle(event):
            raise RuntimeError("الشبكة وقعت")

        event = self.event()
        self.run_command()
        event.refresh_from_db()
        self.assertEqual(event.attempts, 1)
        self.assertIn("الشبكة وقعت", event.last_error)
        self.assertIsNotNone(event.next_attempt_at)
        self.assertGreater(event.next_attempt_at, timezone.now())

        # المحاولة التانية بتستنى أطول (٢^٢ = ٤ ثوان)
        Event.objects.filter(id=event.id).update(next_attempt_at=timezone.now() - timedelta(seconds=1))
        self.run_command()
        event.refresh_from_db()
        self.assertEqual(event.attempts, 2)
        wait = (event.next_attempt_at - timezone.now()).total_seconds()
        self.assertGreaterEqual(wait, 2)

    def test_events_stop_at_the_attempt_limit(self):
        @register("posting.committed")
        def handle(event):
            raise RuntimeError("دائمًا يفشل")

        event = self.event(attempts=5)
        self.run_command()
        event.refresh_from_db()
        self.assertEqual(event.attempts, 5)
        self.assertIsNone(event.processed_at)

    def test_unknown_event_type_is_skipped_with_a_note(self):
        event = self.event(event_type="something.new")
        output = self.run_command()
        event.refresh_from_db()
        self.assertIsNotNone(event.processed_at)
        self.assertIn("لا معالج", event.last_error)
        self.assertIn("متخطّى", output)

    def test_dry_run_changes_nothing(self):
        event = self.event()
        output = self.run_command(dry_run=True)
        event.refresh_from_db()
        self.assertIsNone(event.processed_at)
        self.assertIn("سيعالج", output)

    def test_batch_size_is_respected(self):
        @register("posting.committed")
        def handle(event):
            self.calls.append(event.id)

        for _ in range(3):
            self.event()
        self.run_command(batch=2)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(Event.objects.filter(processed_at__isnull=True).count(), 1)
