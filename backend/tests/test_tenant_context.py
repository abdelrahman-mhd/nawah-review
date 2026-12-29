"""The request transaction sets the tenant context that RLS relies on."""
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from apps.core.models import Company, Membership

from .factories import make_user


class TenantContextTests(TransactionTestCase):
    def setUp(self):
        self.user = make_user("ctx@example.com")
        self.client.force_login(self.user)
        self.client.post(reverse("company_create"), {"name_ar": "شركة السياق"})
        self.company = Company.objects.get(name_ar="شركة السياق")

    def _capture(self, url):
        seen = []

        def wrapper(execute, sql, params, many, context):
            seen.append((sql, params))
            return execute(sql, params, many, context)

        with connection.execute_wrapper(wrapper):
            response = self.client.get(url)
        return response, seen

    def test_context_is_set_inside_the_request_transaction(self):
        response, statements = self._capture(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        context_calls = [
            (sql, params) for sql, params in statements
            if "set_config('app.company_ids'" in sql
        ]
        self.assertTrue(context_calls, "the tenant middleware never set app.company_ids")
        self.assertIn(str(self.company.id), context_calls[0][1][0])

    def test_context_does_not_leak_outside_the_request(self):
        self._capture(reverse("dashboard"))
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('app.company_ids', true)")
            value = cursor.fetchone()[0]
        self.assertIn(value, (None, ""))

    def test_context_includes_every_company_the_user_belongs_to(self):
        second = Company.objects.create(name_ar="شركة ثانية")
        Membership.objects.create(user=self.user, company=second, role="owner")
        self.client.get(reverse("dashboard"))
        session = self.client.session
        self.assertIn(second.id, session.get("company_ids", []))
