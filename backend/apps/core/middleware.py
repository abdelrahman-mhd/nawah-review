"""Tenant transaction middleware.

Design: NAWAH V3.2 §6.2 (point 1 of the second review).
Django runs middleware *before* ATOMIC_REQUESTS opens its per-view
transaction, so `SET LOCAL app.company_ids` inside a plain middleware would
land outside the transaction that runs the queries. This middleware is a
new-style middleware that opens `transaction.atomic()` around the whole
downstream chain (view included) and sets the tenant context inside it.
ATOMIC_REQUESTS is therefore disabled on purpose.
"""
from django.db import connection, transaction

CONTEXT_SQL = "SELECT set_config('app.company_ids', %s, true), set_config('app.user_id', %s, true)"


class TenantTransactionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        company_ids = self._company_ids(request)
        user_id = request.user.id if getattr(request, "user", None) and request.user.is_authenticated else ""
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(CONTEXT_SQL, [",".join(str(c) for c in company_ids), str(user_id)])
            response = self.get_response(request)
        return response

    @staticmethod
    def _company_ids(request):
        session = getattr(request, "session", None)
        if not session:
            return []
        current = session.get("company_id")
        ids = session.get("company_ids") or ([current] if current else [])
        return [int(i) for i in ids if i]
