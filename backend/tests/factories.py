"""Shared test fixtures: a company with the Egyptian starter chart of accounts."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model

from apps.accounts.coa_eg import seed_chart
from apps.core.models import AuditChain, Company, FiscalYear, Membership


def make_company(name="شركة الاختبار", code_prefix=""):
    company = Company.objects.create(name_ar=name)
    chart = seed_chart(company, __import__("apps.accounts.models", fromlist=["Account"]).Account)
    company.round_off_account = chart.get("6999") or next(
        (a for a in chart.values() if a.root_type == "expense" and not a.is_group), None
    )
    company.retained_earnings_account = chart.get("3102")
    company.save(update_fields=["round_off_account", "retained_earnings_account"])
    FiscalYear.objects.create(company=company, name="2026", start_date=date(2026, 1, 1),
                              end_date=date(2026, 12, 31))
    AuditChain.objects.get_or_create(scope_type="company", company=company)
    return company, chart


def make_user(email="owner@example.com", password="TestPass123!"):
    User = get_user_model()
    return User.objects.create_user(username=email, email=email, password=password)


def cash_account(chart):
    return next(a for a in chart.values() if a.account_type == "cash" and not a.is_group)


def income_account(chart):
    return next(a for a in chart.values() if a.root_type == "income" and not a.is_group)


def expense_account(chart):
    return next(a for a in chart.values() if a.root_type == "expense" and not a.is_group and a.account_type == "other")


def money(value):
    return Decimal(value)

def enable_apps(company, *keys):
    """تفعيل تطبيقات اختيارية في اختبار — الافتراضي إنها مقفولة."""
    from apps.core.app_access import set_enabled

    for key in keys:
        set_enabled(company, key, True)
