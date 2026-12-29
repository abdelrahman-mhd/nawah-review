"""Registration, company onboarding and company switching."""
from datetime import date

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.accounts.coa_eg import seed_chart
from apps.core.models import AccountingPeriod, AuditChain, Company, FiscalYear, Membership
from apps.core.services import write_audit


def register(request):
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, "تم إنشاء الحساب. الخطوة التالية: أنشئ شركتك.")
        return redirect("company_create")
    return render(request, "core/register.html", {"form": form})


CURRENCIES = [
    ("EGP", "جنيه مصري (EGP)"),
    ("SAR", "ريال سعودي (SAR)"),
    ("AED", "درهم إماراتي (AED)"),
    ("USD", "دولار أمريكي (USD)"),
    ("EUR", "يورو (EUR)"),
    ("KWD", "دينار كويتي (KWD)"),
    ("QAR", "ريال قطري (QAR)"),
    ("JOD", "دينار أردني (JOD)"),
]


@login_required
@require_http_methods(["GET", "POST"])
def company_create(request):
    if request.method == "POST":
        name = (request.POST.get("name_ar") or "").strip()
        currency = (request.POST.get("currency_code") or "EGP").strip().upper()[:3]
        if currency not in {"EGP", "SAR", "AED", "USD", "EUR", "KWD", "QAR", "BHD", "OMR", "JOD"}:
            messages.error(request, "العملة غير مدعومة — اختر من القائمة.")
            return render(request, "core/company_form.html", {"today": date.today(), "currencies": CURRENCIES})
        start_month = int(request.POST.get("fiscal_year_start_month") or 1)
        if not name:
            messages.error(request, "اسم الشركة مطلوب.")
            return render(request, "core/company_form.html", {"today": date.today(), "currencies": CURRENCIES})

        company = Company.objects.create(
            name_ar=name, currency_code=currency, fiscal_year_start_month=start_month
        )
        accounts = seed_chart(company, __import__("apps.accounts.models", fromlist=["Account"]).Account)
        company.round_off_account = accounts.get("5199")
        company.retained_earnings_account = accounts.get("3102")
        company.save(update_fields=["round_off_account", "retained_earnings_account"])

        year = date.today().year
        FiscalYear.objects.create(
            company=company, name=str(year), start_date=date(year, 1, 1), end_date=date(year, 12, 31)
        )
        for month in range(1, 13):
            start = date(year, month, 1)
            end = date(year + (month == 12), (month % 12) + 1, 1)
            AccountingPeriod.objects.create(
                company=company, name=f"{year}-{month:02d}", start_date=start, end_date=end
            )
        AuditChain.objects.get_or_create(scope_type="company", company=company)
        Membership.objects.create(user=request.user, company=company, role="owner")

        from apps.core.app_access import seed_defaults

        seed_defaults(company)

        write_audit(
            company_id=company.id,
            actor_id=request.user.id,
            action="company.created",
            entity_type="Company",
            entity_id=str(company.id),
            after={"name": company.name_ar, "currency": company.currency_code},
        )
        request.session["company_id"] = company.id
        request.session["company_ids"] = [
            m.company_id for m in Membership.objects.filter(user=request.user, is_active=True)
        ]
        messages.success(request, f"تم إنشاء «{company.name_ar}» بشجرة حسابات جاهزة.")
        return redirect("dashboard")
    return render(request, "core/company_form.html", {"today": date.today(), "currencies": CURRENCIES})


@login_required
def company_switch(request, company_id):
    membership = get_object_or_404(Membership, user=request.user, company_id=company_id, is_active=True)
    request.session["company_id"] = membership.company_id
    return redirect("dashboard")


@login_required
def notification_list(request):
    """التنبيهات الداخلية: قائمة بالرابط لكل مستند، وتحديد الكل كمقروء."""
    from apps.core.models import Company
    from apps.core.notifications import latest, mark_all_read, unread_count

    company = Company.objects.filter(pk=request.session.get("company_id")).first()
    if company is None:
        membership = (Membership.objects.filter(user=request.user, is_active=True)
                      .select_related("company").first())
        company = membership.company if membership else None
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        mark_all_read(company)
        messages.success(request, "تم تحديد كل التنبيهات كمقروءة.")
        return redirect("notification_list")

    return render(request, "core/notifications.html", {
        "company": company, "notifications": latest(company, limit=100),
        "unread": unread_count(company, request.user),
    })
