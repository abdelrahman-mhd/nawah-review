"""Minimal JSON API for phase 0 (health + trial balance)."""
from django.db import connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET


@require_GET
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    return JsonResponse({"status": "ok", "service": "nawah"})


@require_GET
def trial_balance(request):
    from apps.ledger.services import trial_balance as build
    from apps.ledger.views import _current_company

    if not request.user.is_authenticated:
        return JsonResponse({"error": "AUTH_REQUIRED"}, status=401)
    company = _current_company(request)
    if company is None:
        return JsonResponse({"error": "NO_COMPANY"}, status=400)
    report = build(company)
    return JsonResponse(
        {
            "company": company.name_ar,
            "balanced": report["balanced"],
            "total_debit": str(report["total_debit"]),
            "total_credit": str(report["total_credit"]),
            "rows": [
                {"code": r["account__code"], "name": r["account__name_ar"],
                 "debit": str(r["debit"]), "credit": str(r["credit"]), "balance": str(r["balance"])}
                for r in report["rows"]
            ],
        }
    )
