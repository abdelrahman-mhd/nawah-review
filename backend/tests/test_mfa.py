"""MFA: TOTP math, replay protection, backup codes and the login flow."""
import base64
import os
import time
from unittest import mock

from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from apps.core import mfa
from apps.core.models import MFADevice

from .factories import make_user

os.environ.setdefault("NAWAH_PII_KEY", base64.urlsafe_b64encode(b"m" * 32).decode().rstrip("="))

# RFC 6238 test secret (ASCII "12345678901234567890").
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


class TotpMathTests(TestCase):
    def test_rfc_6238_vector(self):
        code, step = mfa.code_at(RFC_SECRET, timestamp=59)
        self.assertEqual(code, "287082")
        self.assertEqual(step, 1)

    def test_codes_change_every_step(self):
        first, _ = mfa.code_at(RFC_SECRET, timestamp=59)
        second, _ = mfa.code_at(RFC_SECRET, timestamp=90)
        self.assertNotEqual(first, second)

    def test_verify_accepts_one_step_of_clock_drift(self):
        now = 1_000_000
        previous, _ = mfa.code_at(RFC_SECRET, timestamp=now - 30)
        self.assertIsNotNone(mfa.verify(RFC_SECRET, previous, timestamp=now))
        old, _ = mfa.code_at(RFC_SECRET, timestamp=now - 120)
        self.assertIsNone(mfa.verify(RFC_SECRET, old, timestamp=now))

    def test_a_code_cannot_be_replayed(self):
        now = 1_000_000
        code, step = mfa.code_at(RFC_SECRET, timestamp=now)
        self.assertEqual(mfa.verify(RFC_SECRET, code, last_step=None, timestamp=now), step)
        self.assertIsNone(mfa.verify(RFC_SECRET, code, last_step=step, timestamp=now))

    def test_bad_input_is_refused(self):
        for bad in ("", "abcdef", "12345", "1234567"):
            self.assertIsNone(mfa.verify(RFC_SECRET, bad))

    def test_backup_codes_are_unique_and_hashed(self):
        codes = mfa.generate_backup_codes()
        self.assertEqual(len(codes), 8)
        self.assertEqual(len(set(codes)), 8)
        self.assertNotEqual(mfa.hash_backup_code(codes[0]), codes[0])


@override_settings(MFA_ENABLED=True)
class MfaLoginFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        os.environ.setdefault("NAWAH_PII_KEY", base64.urlsafe_b64encode(b"m" * 32).decode().rstrip("="))
        self.user = make_user("mfa@example.com", password="RightPass123!")
        self.device = MFADevice(user=self.user)
        self.device.set_secret(RFC_SECRET)
        self.device.confirmed_at = __import__("django.utils.timezone", fromlist=["now"]).now()
        self.device.last_step = 0
        self.device.backup_codes = [mfa.hash_backup_code("BACKUP1234")]
        self.device.save()

    def test_password_alone_does_not_open_a_session(self):
        client = Client()
        response = client.post("/login/", {"username": "mfa@example.com", "password": "RightPass123!"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/login/otp/")
        self.assertNotIn("_auth_user_id", client.session)

    def test_the_code_completes_the_login(self):
        client = Client()
        client.post("/login/", {"username": "mfa@example.com", "password": "RightPass123!"})
        code, _ = mfa.code_at(RFC_SECRET)
        response = client.post("/login/otp/", {"code": code})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/")
        self.assertIn("_auth_user_id", client.session)

    def test_a_wrong_code_keeps_the_session_closed(self):
        client = Client()
        client.post("/login/", {"username": "mfa@example.com", "password": "RightPass123!"})
        response = client.post("/login/otp/", {"code": "000000"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", client.session)

    def test_a_backup_code_works_once(self):
        client = Client()
        client.post("/login/", {"username": "mfa@example.com", "password": "RightPass123!"})
        ok = client.post("/login/otp/", {"code": "BACKUP1234"})
        self.assertEqual(ok.status_code, 302)
        client.post("/logout/")
        again = Client()
        again.post("/login/", {"username": "mfa@example.com", "password": "RightPass123!"})
        refused = again.post("/login/otp/", {"code": "BACKUP1234"})
        self.assertEqual(refused.status_code, 200)
        self.assertNotIn("_auth_user_id", again.session)

    def test_enrolment_confirm_issues_backup_codes(self):
        user = make_user("enrol@example.com", password="RightPass123!")
        client = Client()
        client.force_login(user)
        page = client.get("/security/mfa/")
        self.assertEqual(page.status_code, 200)
        device = MFADevice.objects.get(user=user)
        code, _ = mfa.code_at(device.secret())
        confirmed = client.post("/security/mfa/confirm/", {"code": code})
        self.assertEqual(confirmed.status_code, 200)
        device.refresh_from_db()
        self.assertTrue(device.confirmed)
        self.assertEqual(len(device.backup_codes), 8)


class MfaDisabledTests(TestCase):
    """With the flag off (the default), login is username + password only."""

    def setUp(self):
        cache.clear()
        os.environ.setdefault("NAWAH_PII_KEY", base64.urlsafe_b64encode(b"m" * 32).decode().rstrip("="))
        self.user = make_user("plain@example.com", password="RightPass123!")
        from django.utils import timezone

        device = MFADevice(user=self.user, confirmed_at=timezone.now())
        device.set_secret(RFC_SECRET)
        device.save()

    def test_a_confirmed_device_is_ignored_when_mfa_is_off(self):
        client = Client()
        response = client.post("/login/", {"username": "plain@example.com", "password": "RightPass123!"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/apps/")  # بعد الدخول: شاشة التطبيقات
        self.assertIn("_auth_user_id", client.session)

    def test_the_setup_screen_says_the_feature_is_off(self):
        client = Client()
        client.force_login(self.user)
        response = client.get("/security/mfa/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/")
