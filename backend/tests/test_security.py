"""Security hardening: headers, login throttling, production settings."""
from django.core.cache import cache
from django.test import Client, TestCase

from .factories import make_user


class SecurityHeaderTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_csp_and_permissions_headers_are_set(self):
        response = self.client.get("/login/")
        self.assertEqual(response.status_code, 200)
        csp = response["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertIn("camera=()", response["Permissions-Policy"])

    def test_no_inline_scripts_in_shipped_templates(self):
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent / "templates"
        offenders = []
        for path in root.rglob("*.html"):
            text = path.read_text()
            if "<script>" in text or "onclick=" in text or "onload=" in text:
                offenders.append(str(path.relative_to(root)))
        self.assertEqual(offenders, [])


class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user("throttle@example.com", password="RightPass123!")

    def test_six_failures_lock_the_account_for_the_window(self):
        client = Client()
        for _ in range(6):
            client.post("/login/", {"username": "throttle@example.com", "password": "wrong"})
        blocked = client.post("/login/", {"username": "throttle@example.com", "password": "RightPass123!"})
        self.assertEqual(blocked.status_code, 429)
        self.assertContains(blocked, "محاولات دخول كثيرة", status_code=429)

    def test_a_successful_login_clears_the_counter(self):
        client = Client()
        for _ in range(3):
            client.post("/login/", {"username": "throttle@example.com", "password": "wrong"})
        ok = client.post("/login/", {"username": "throttle@example.com", "password": "RightPass123!"})
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(cache.get("login:127.0.0.1:throttle@example.com", 0), 0)


class ProductionSettingsTests(TestCase):
    def _load_prod(self):
        import importlib
        import sys

        sys.modules.pop("config.settings.prod", None)
        return importlib.import_module("config.settings.prod")

    def test_prod_defaults_fail_closed(self):
        import os

        os.environ["DJANGO_SECRET_KEY"] = "x" * 60
        os.environ["DJANGO_ALLOWED_HOSTS"] = "erp.example.com"
        prod = self._load_prod()
        self.assertFalse(prod.DEBUG)
        self.assertTrue(prod.SECURE_SSL_REDIRECT)
        self.assertTrue(prod.SESSION_COOKIE_SECURE)
        self.assertTrue(prod.SESSION_COOKIE_HTTPONLY)
        self.assertTrue(prod.CSRF_COOKIE_SECURE)
        self.assertGreaterEqual(prod.SECURE_HSTS_SECONDS, 31536000)
        self.assertTrue(prod.SECURE_HSTS_PRELOAD)
        self.assertEqual(prod.SESSION_COOKIE_AGE, 8 * 3600)
        self.assertEqual(prod.ALLOWED_HOSTS, ["erp.example.com"])
        self.assertIn("Argon2PasswordHasher", prod.PASSWORD_HASHERS[0])

    def test_prod_refuses_the_development_secret(self):
        import os

        os.environ["DJANGO_SECRET_KEY"] = "dev-only-not-for-production"
        os.environ["DJANGO_ALLOWED_HOSTS"] = "erp.example.com"
        with self.assertRaises(RuntimeError):
            self._load_prod()
