"""شاشات القيود اليومية: إنشاء، تعديل مسودة، حذف مسودة، ترحيل، وعكس.

المنطق المحاسبي كله في الخدمات القائمة (`post_journal`, `reverse_journal`)؛
الملف ده للفورم والتحقق الشكلي بس.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import Account
from apps.core.approvals import ApprovalRequired
from apps.core.dates import parse_eg_date
from apps.core.permissions import PermissionDenied
from apps.ledger.models import JournalEntry, JournalLine
from apps.ledger.services import PostingError, post_journal, reverse_journal
from apps.core.dashboard_ui import _current_company


class JournalFormError(Exception):
    """خطأ في سطور القيد، بيتعرض للمستخدم كرسالة."""


def _journal_accounts(company):
    return Account.objects.filter(company=company, is_group=False,
                                  deleted_at__isnull=True).order_by("code")


def _journal_rows(journal=None, minimum=5):
    """سطور الفورم: سطور القيد الحالية + صفوف فاضية لحد الحد الأدنى."""
    rows = []
    if journal is not None:
        for line in journal.lines.order_by("line_no"):
            rows.append({
                "account_id": line.account_id,
                "debit": line.debit if line.debit else "",
                "credit": line.credit if line.credit else "",
                "description": line.description,
            })
    while len(rows) < minimum:
        rows.append({"account_id": "", "debit": "", "credit": "", "description": ""})
    return rows


def _journal_context(company, journal=None, today=None):
    return {
        "company": company,
        "accounts": _journal_accounts(company),
        "today": today or date.today(),
        "journal": journal,
        "rows": _journal_rows(journal),
    }


def _parse_lines(request):
    """سطور القيد من الفورم، مع تحقق التوازن قبل أي كتابة."""
    account_ids = request.POST.getlist("account[]")
    debits = request.POST.getlist("debit[]")
    credits = request.POST.getlist("credit[]")
    descriptions = request.POST.getlist("description[]")
    rows = []
    for index, account_id in enumerate(account_ids):
        if not account_id:
            continue
        raw_debit = (debits[index] if index < len(debits) else "") or "0"
        raw_credit = (credits[index] if index < len(credits) else "") or "0"
        try:
            debit = Decimal(raw_debit.replace(",", ""))
            credit = Decimal(raw_credit.replace(",", ""))
        except (InvalidOperation, IndexError):
            raise JournalFormError("صيغة المبلغ غير صحيحة.")
        if debit == 0 and credit == 0:
            continue
        if debit < 0 or credit < 0:
            raise JournalFormError("المبلغ مينفعش يكون سالب.")
        rows.append({
            "account_id": int(account_id),
            "debit": debit,
            "credit": credit,
            "description": (descriptions[index] if index < len(descriptions) else "")[:300],
        })
    if len(rows) < 2:
        raise JournalFormError("القيد يحتاج سطرين على الأقل.")
    total_debit = sum((row["debit"] for row in rows), Decimal("0"))
    total_credit = sum((row["credit"] for row in rows), Decimal("0"))
    if total_debit != total_credit:
        raise JournalFormError(
            f"القيد غير متوازن: مدين {total_debit} مقابل دائن {total_credit}."
        )
    return rows


def _replace_lines(journal, rows):
    journal.lines.all().delete()
    for number, row in enumerate(rows, start=1):
        JournalLine.objects.create(
            journal=journal, line_no=number, account_id=row["account_id"],
            debit=row["debit"], credit=row["credit"], description=row["description"],
        )


def _posting_date(request):
    typed = request.POST.get("posting_date_text") or request.POST.get("posting_date") or ""
    return parse_eg_date(typed) if typed else date.today()


@login_required
def journal_create(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        posting_date = _posting_date(request)
        if posting_date is None:
            messages.error(request, "تاريخ الترحيل غير صحيح. استخدم الصيغة يوم/شهر/سنة، مثال 28/12/2026.")
            return render(request, "ledger/journal_form.html", _journal_context(company))
        try:
            rows = _parse_lines(request)
        except JournalFormError as error:
            messages.error(request, str(error))
            return render(request, "ledger/journal_form.html", _journal_context(company))
        journal = JournalEntry.objects.create(
            company=company, posting_date=posting_date,
            notes=request.POST.get("notes", ""), created_by=request.user,
        )
        _replace_lines(journal, rows)
        messages.info(request, "حُفظت مسودة غير مرحّلة. اضغط «اعتماد وترحيل» لإدخالها الدفتر.")
        return redirect("journal_list")

    return render(request, "ledger/journal_form.html", _journal_context(company))


@login_required
def journal_edit(request, pk):
    """تعديل مسودة قيد. القيد المرحّل مينفعش يتعدّل — عكسه بقيد عكسي."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    journal = get_object_or_404(JournalEntry, pk=pk, company=company)
    if journal.status != "draft":
        messages.error(request, "القيد ده مرحّل، مينفعش يتعدّل. لو غلط، اعمله قيد عكسي.")
        return redirect("journal_list")

    if request.method == "POST":
        posting_date = _posting_date(request)
        if posting_date is None:
            messages.error(request, "تاريخ الترحيل غير صحيح. استخدم الصيغة يوم/شهر/سنة.")
            return render(request, "ledger/journal_form.html", _journal_context(company, journal))
        try:
            rows = _parse_lines(request)
        except JournalFormError as error:
            messages.error(request, str(error))
            return render(request, "ledger/journal_form.html", _journal_context(company, journal))
        journal.posting_date = posting_date
        journal.notes = request.POST.get("notes", "")
        journal.save(update_fields=["posting_date", "notes"])
        _replace_lines(journal, rows)
        messages.success(request, "تم تحديث المسودة.")
        return redirect("journal_list")

    return render(request, "ledger/journal_form.html", _journal_context(company, journal))


@login_required
@require_POST
def journal_delete(request, pk):
    """حذف مسودة قيد. المرحّل مينفعش يتحذف — عكسه بقيد عكسي."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    journal = get_object_or_404(JournalEntry, pk=pk, company=company)
    if journal.status != "draft":
        messages.error(request, "القيد ده مرحّل، مينفعش يتحذف. اعمله قيد عكسي.")
        return redirect("journal_list")
    label = journal.doc_number or f"JE#{journal.pk}"
    journal.lines.all().delete()
    journal.delete()
    messages.success(request, f"تم حذف المسودة {label}.")
    return redirect("journal_list")


@login_required
@require_POST
def journal_post(request, pk):
    company = _current_company(request)
    journal = get_object_or_404(JournalEntry, pk=pk, company=company)
    try:
        posting = post_journal(journal, actor=request.user,
                               request_id=request.headers.get("X-Request-ID", ""))
        messages.success(request, f"تم ترحيل القيد {journal.doc_number} — رقم الترحيل {posting.id}.")
    except (PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
    return redirect("journal_list")


@login_required
@require_POST
def journal_reverse(request, pk):
    company = _current_company(request)
    journal = get_object_or_404(JournalEntry, pk=pk, company=company)
    try:
        reversal = reverse_journal(
            journal, actor=request.user, reason=request.POST.get("reason", ""),
            request_id=request.headers.get("X-Request-ID", ""),
        )
        messages.success(request, f"تم عكس القيد {journal.doc_number} بترحيل #{reversal.id}.")
    except (PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
    return redirect("journal_list")
