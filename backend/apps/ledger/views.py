"""Ledger screens: dashboard, journal entry, trial balance."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db.models import Q
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_http_methods

from apps.accounts.models import Account
from apps.core.dates import parse_eg_date
from apps.core.approvals import ApprovalRequired
from apps.core.permissions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.db.models import ProtectedError
from apps.tax.services import VAT_STANDARD_RATE
from apps.ledger.invoicing import create_invoice, post_invoice
from apps.ledger.models import BankStatement, CostCenter, Invoice, JournalEntry, JournalLine, Payment
from apps.ledger.paging import paginate
from apps.ledger.payments import post_payment
from apps.ledger.aging import aging, party_statement
from apps.ledger.cashflow import cash_flow
from apps.ledger.reports import sales_report
from apps.ledger.returns import return_invoice
from apps.ledger.bank_actions import BankError, delete_statement, edit_statement
from apps.ledger.payment_actions import PaymentError, cancel_payment
from apps.ledger.services import (
    PostingError,
    account_ledger,
    post_journal,
    reverse_journal,
    trial_balance as build_trial_balance,
)


def _current_company(request):
    from apps.core.models import Company, Membership

    company_id = request.session.get("company_id")
    if company_id:
        membership = Membership.objects.filter(
            user=request.user, company_id=company_id, is_active=True
        ).first()
        if membership:
            return membership.company
    membership = Membership.objects.filter(user=request.user, is_active=True).first()
    if membership:
        request.session["company_id"] = membership.company_id
        return membership.company
    return None


@login_required
def dashboard(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.ledger.models import GLEntry, JournalEntry, Posting

    context = {
        "company": company,
        "journal_count": JournalEntry.objects.filter(company=company).count(),
        "posting_count": Posting.objects.filter(company=company).count(),
        "entry_count": GLEntry.objects.filter(company=company).count(),
        "accounts_count": Account.objects.filter(company=company, deleted_at__isnull=True).count(),
    }
    return render(request, "ledger/dashboard.html", context)


@login_required
def journal_list(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    query = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    journals = JournalEntry.objects.filter(company=company).order_by("-id")
    if query:
        journals = journals.filter(Q(doc_number__icontains=query) | Q(notes__icontains=query))
    if status:
        journals = journals.filter(status=status)
    page, qs_no_page = paginate(request, journals)
    return render(request, "ledger/journal_list.html", {
        "company": company, "journals": page, "page_obj": page, "qs_no_page": qs_no_page,
        "q": query, "status": status, "status_choices": JournalEntry.STATUS,
    })


def _journal_accounts(company):
    return Account.objects.filter(company=company, is_group=False, deleted_at__isnull=True).order_by("code")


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


from apps.ledger.journal_views import (  # noqa: E402,F401
    journal_create, journal_delete, journal_edit, journal_post, journal_reverse,
)


@login_required
def account_statement(request, account_id):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    account = get_object_or_404(Account, pk=account_id, company=company)
    date_from = parse_eg_date(request.GET.get("from_text") or request.GET.get("from"))
    date_to = parse_eg_date(request.GET.get("to_text") or request.GET.get("to"))
    statement = account_ledger(company, account.id, date_from=date_from, date_to=date_to)
    return render(
        request,
        "ledger/account_statement.html",
        {"company": company, "account": account, "statement": statement,
         "date_from": date_from.strftime("%d/%m/%Y") if date_from else "",
         "date_to": date_to.strftime("%d/%m/%Y") if date_to else "",
         "date_from_iso": date_from.isoformat() if date_from else "",
         "date_to_iso": date_to.isoformat() if date_to else ""},
    )


def _decimal_or_zero(raw):
    """رقم من نص المستخدم، مع فواصل الآلاف؛ النص الفارغ صفر."""
    try:
        return Decimal((raw or "0").replace(",", "").strip() or "0")
    except (InvalidOperation, TypeError, AttributeError):
        return Decimal("0")


def _cost_center_choice(company, request):
    """مركز التكلفة المختار في شريط الفترة (?cc=)، أو None يعني «كل المراكز»."""
    raw = (request.GET.get("cc") or "").strip()
    if not raw:
        return None
    try:
        return CostCenter.objects.filter(company=company, pk=int(raw)).first()
    except (TypeError, ValueError):
        return None


def _cost_center_options(company):
    """خيارات القائمة: كل مراكز المنشأة، الأب قبل أبنائه."""
    centers = list(CostCenter.objects.filter(company=company).select_related("parent"))
    return sorted(centers, key=lambda c: (c.name if c.parent_id is None else f"{c.parent.name} {c.name}"))


@login_required
def trial_balance(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from = parse_eg_date(request.GET.get("from_text") or request.GET.get("from"))
    date_to = parse_eg_date(request.GET.get("to_text") or request.GET.get("to"))
    cost_center = _cost_center_choice(company, request)
    report = build_trial_balance(company, date_from=date_from, date_to=date_to, cost_center=cost_center)
    return render(request, "ledger/trial_balance.html", {
        "company": company,
        "report": report,
        "cost_center": cost_center,
        "cost_centers": _cost_center_options(company),
        "date_from": date_from.strftime("%d/%m/%Y") if date_from else "",
        "date_to": date_to.strftime("%d/%m/%Y") if date_to else "",
    })


def _statement_period(company, request):
    """فترة التقرير: من الطلب، وإلا الفترة المفتوحة، وإلا السنة المالية حتى اليوم."""
    from apps.core.models import AccountingPeriod
    from apps.ledger.statements import fiscal_year_start

    date_from = parse_eg_date(request.GET.get("from_text") or request.GET.get("from"))
    date_to = parse_eg_date(request.GET.get("to_text") or request.GET.get("to"))
    if date_from and date_to:
        return date_from, date_to
    period = (AccountingPeriod.objects.filter(company=company, status="open")
              .order_by("start_date").first())
    if period is not None:
        return date_from or period.start_date, date_to or period.end_date
    today = date.today()
    return date_from or fiscal_year_start(company, today), date_to or today


@login_required
def income_statement_view(request):
    from apps.ledger.statements import income_statement

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from, date_to = _statement_period(company, request)
    cost_center = _cost_center_choice(company, request)
    report = income_statement(company, date_from, date_to, cost_center=cost_center)
    return render(request, "ledger/income_statement.html", {
        "company": company,
        "report": report,
        "cost_center": cost_center,
        "cost_centers": _cost_center_options(company),
        "date_from": date_from.strftime("%d/%m/%Y"),
        "date_to": date_to.strftime("%d/%m/%Y"),
    })


@login_required
def balance_sheet_view(request):
    from apps.ledger.statements import balance_sheet

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    as_of = parse_eg_date(request.GET.get("to_text") or request.GET.get("to")) or date.today()
    cost_center = _cost_center_choice(company, request)
    report = balance_sheet(company, as_of, cost_center=cost_center)
    return render(request, "ledger/balance_sheet.html", {
        "company": company,
        "report": report,
        "cost_center": cost_center,
        "cost_centers": _cost_center_options(company),
        "date_to": as_of.strftime("%d/%m/%Y"),
    })


@login_required
def invoice_list(request, default_kind=""):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    query = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    kind = (request.GET.get("kind") or default_kind or "").strip()
    from_text = (request.GET.get("from_text") or "").strip()
    to_text = (request.GET.get("to_text") or "").strip()
    date_from = parse_eg_date(from_text) if from_text else None
    date_to = parse_eg_date(to_text) if to_text else None
    invoices = Invoice.objects.filter(company=company).order_by("-id")
    if query:
        invoices = invoices.filter(Q(doc_number__icontains=query) | Q(customer_name__icontains=query))
    if status:
        invoices = invoices.filter(status=status)
    if kind:
        invoices = invoices.filter(kind=kind)
    if date_from:
        invoices = invoices.filter(posting_date__gte=date_from)
    if date_to:
        invoices = invoices.filter(posting_date__lte=date_to)
    page, qs_no_page = paginate(request, invoices)
    return render(request, "ledger/invoice_list.html", {
        "company": company, "invoices": page, "page_obj": page, "qs_no_page": qs_no_page,
        "q": query, "status": status, "kind": kind,
        "from_text": date_from.strftime("%d/%m/%Y") if date_from else "",
        "to_text": date_to.strftime("%d/%m/%Y") if date_to else "",
        "status_choices": Invoice.STATUS, "kind_choices": Invoice.KINDS,
    })


@login_required
def sales_invoice_list(request):
    """مدخل تطبيق المبيعات: نفس شاشة الفواتير بافتراضي «بيع»."""
    return invoice_list(request, default_kind="sales")


@login_required
def purchase_bill_list(request):
    """مدخل تطبيق المشتريات: نفس شاشة الفواتير بافتراضي «شراء»."""
    return invoice_list(request, default_kind="purchase")


from apps.ledger.invoice_views import (  # noqa: E402,F401
    invoice_create, invoice_delete, invoice_duplicate, invoice_edit,
)


@login_required
def invoice_detail(request, pk):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.ledger.installments import default_term, schedule_summary
    from apps.ledger.models import PaymentTerm

    invoice = get_object_or_404(Invoice, pk=pk, company=company)
    lines = list(invoice.lines.order_by("line_no"))
    subtotal = sum((line.amount for line in lines), Decimal("0"))
    from apps.ledger.print_templates import print_context

    return render(request, "ledger/invoice_print.html",
                  {"company": company, "invoice": invoice, "lines": lines, "subtotal": subtotal,
                   "schedule": schedule_summary(invoice), **print_context(company, "invoice"),
                   "terms": PaymentTerm.objects.filter(company=company),
                   "default_term": default_term(company)})


@login_required
@require_POST
def invoice_schedule(request, pk):
    """توليد جدول سداد لفاتورة: عدد الأقساط وأول استحقاق والفاصل."""
    from apps.ledger.installments import create_schedule
    from apps.ledger.services import PostingError

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    invoice = get_object_or_404(Invoice, pk=pk, company=company)
    term = None
    if request.POST.get("term"):
        from apps.ledger.models import PaymentTerm

        term = PaymentTerm.objects.filter(company=company, pk=request.POST.get("term") or 0).first()
    try:
        rows = create_schedule(
            invoice,
            count=request.POST.get("count") or None,
            first_due_days=request.POST.get("first_due_days") or None,
            interval_days=request.POST.get("interval_days") or None,
            term=term, replace=True,
        )
    except PostingError as exc:
        messages.error(request, exc.message)
        return redirect("invoice_detail", pk=invoice.pk)
    messages.success(request, f"جُدولت الفاتورة على {len(rows)} أقساط.")
    return redirect("invoice_detail", pk=invoice.pk)


@login_required
def installment_list(request):
    """جدول السداد: المتأخرات أولًا، ثم بقية الأقساط القائمة."""
    from apps.ledger.installments import overdue_report
    from apps.ledger.models import Installment

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    report = overdue_report(company)
    upcoming = (Installment.objects.filter(company=company, due_date__gte=timezone.localdate())
                .select_related("invoice").order_by("due_date")[:40])
    return render(request, "ledger/installments.html", {
        "company": company,
        "report": report,
        "upcoming": upcoming,
        "today": timezone.localdate(),
    })


@login_required
@require_POST
def invoice_post(request, pk):
    company = _current_company(request)
    invoice = get_object_or_404(Invoice, pk=pk, company=company)
    try:
        posting = post_invoice(invoice, actor=request.user, request_id=request.headers.get("X-Request-ID", ""))
        from django.urls import reverse

        from apps.core.notifications import check_reorder_levels, notify

        notify(company, kind="invoice",
               title=f"اعتُمدت الفاتورة {invoice.doc_number}",
               body=f"{invoice.customer_name} — {invoice.grand_total} {company.currency_code}",
               url=reverse("invoice_detail", args=[invoice.id]))
        check_reorder_levels(company)
        messages.success(request, f"تم اعتماد الفاتورة {invoice.doc_number} — ترحيل #{posting.id}.")
    except (PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, 'message', str(exc)))
    return redirect("invoice_list")


@login_required
def payment_list(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    query = (request.GET.get("q") or "").strip()
    kind = (request.GET.get("kind") or "").strip()
    from_text = (request.GET.get("from_text") or "").strip()
    to_text = (request.GET.get("to_text") or "").strip()
    date_from = parse_eg_date(from_text) if from_text else None
    date_to = parse_eg_date(to_text) if to_text else None
    from apps.ledger.models import PaymentMethod

    payments = Payment.objects.filter(company=company).select_related("invoice", "method").order_by("-id")
    if query:
        payments = payments.filter(Q(doc_number__icontains=query) | Q(party_name__icontains=query))
    if kind:
        payments = payments.filter(kind=kind)
    if date_from:
        payments = payments.filter(posting_date__gte=date_from)
    if date_to:
        payments = payments.filter(posting_date__lte=date_to)
    page, qs_no_page = paginate(request, payments)
    open_invoices = Invoice.objects.filter(company=company, status="posted").order_by("-id")[:100]
    return render(request, "ledger/payment_list.html",
                  {"company": company, "payments": page, "page_obj": page, "qs_no_page": qs_no_page,
                   "open_invoices": open_invoices, "today": date.today(),
                   "methods": PaymentMethod.objects.filter(company=company, is_active=True),
                   "q": query, "kind": kind, "kind_choices": Payment.KINDS,
                   "from_text": date_from.strftime("%d/%m/%Y") if date_from else "",
                   "to_text": date_to.strftime("%d/%m/%Y") if date_to else ""})


@login_required
@require_POST
def payment_create(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    typed_date = request.POST.get("posting_date_text") or request.POST.get("posting_date") or ""
    posting_date = parse_eg_date(typed_date) if typed_date else date.today()
    if posting_date is None:
        messages.error(request, "تاريخ السند غير صحيح. استخدم الصيغة يوم/شهر/سنة.")
        return redirect("payment_list")
    try:
        amount = Decimal((request.POST.get("amount") or "0").replace(",", ""))
    except (InvalidOperation, ValueError):
        messages.error(request, "مبلغ السند غير صحيح.")
        return redirect("payment_list")
    invoice = None
    invoice_id = request.POST.get("invoice_id")
    if invoice_id:
        invoice = Invoice.objects.filter(pk=invoice_id, company=company).first()
    try:
        from apps.ledger.models import PaymentMethod

        method = PaymentMethod.objects.filter(
            company=company, is_active=True, pk=request.POST.get("method") or 0).first()
        payment = post_payment(
            company, posting_date=posting_date, amount=amount,
            kind=request.POST.get("kind") or "receipt",
            party_name=(request.POST.get("party_name") or "").strip(),
            invoice=invoice, method=method, actor=request.user,
            request_id=request.headers.get("X-Request-ID", ""),
        )
        messages.success(request, f"تم ترحيل السند {payment.doc_number} بمبلغ {payment.amount}.")
    except (PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, 'message', str(exc)))
    return redirect("payment_list")


@login_required
@require_http_methods(["GET", "POST"])
def bank_statement_edit(request, pk):
    """تعديل بيانات كشف بنكي: الاسم، الفترة، والرصيدين."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    if request.method == "POST":
        try:
            edit_statement(statement, request.POST, actor=request.user)
            messages.success(request, "تم تحديث بيانات الكشف.")
            return redirect("bank_statement_detail", pk=statement.pk)
        except (BankError, PermissionDenied) as exc:
            messages.error(request, getattr(exc, "message", str(exc)))
    return render(request, "ledger/bank_statement_form.html", {
        "company": company,
        "statement": statement,
        "bank_accounts": Account.objects.filter(
            company=company, account_type="bank", is_group=False, deleted_at__isnull=True),
        "today": date.today(),
    })


@login_required
@require_POST
def bank_statement_delete(request, pk):
    """حذف كشف بنكي — مرفوض لو فيه سطور مطابقة."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    try:
        delete_statement(statement, actor=request.user)
        messages.success(request, "تم حذف الكشف.")
    except (BankError, PermissionDenied) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
        return redirect("bank_statement_detail", pk=statement.pk)
    return redirect("bank_statement_list")


@login_required
@require_POST
def payment_cancel(request, pk):
    """إلغاء سند: قيد عكسي وفك التخصيصات — السند بيفضل في السجل بحالة «ملغى»."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    payment = get_object_or_404(Payment, pk=pk, company=company)
    try:
        cancel_payment(payment, actor=request.user, reason=request.POST.get("reason", ""))
        messages.success(request, f"تم إلغاء السند {payment.doc_number or payment.pk} بقيد عكسي.")
    except (PaymentError, PermissionDenied) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
    return redirect("payment_list")


@login_required
@require_POST
def invoice_return(request, pk):
    company = _current_company(request)
    invoice = get_object_or_404(Invoice, pk=pk, company=company)
    try:
        posting = return_invoice(
            invoice,
            amount=(request.POST.get("amount") or "").strip() or None,
            posting_date=parse_eg_date(request.POST.get("posting_date_text")) or date.today(),
            reason=request.POST.get("reason", ""),
            actor=request.user,
            request_id=request.headers.get("X-Request-ID", ""),
        )
        messages.success(request, f"تم رد الفاتورة {invoice.doc_number} — ترحيل عكسي #{posting.id}.")
    except (PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, 'message', str(exc)))
    return redirect("invoice_list")


@login_required
def sales_report_view(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from = parse_eg_date(request.GET.get("from_text") or request.GET.get("from"))
    date_to = parse_eg_date(request.GET.get("to_text") or request.GET.get("to"))
    report = sales_report(company, date_from=date_from, date_to=date_to)
    return render(request, "ledger/sales_report.html", {
        "company": company, "report": report,
        "date_from": date_from.strftime("%d/%m/%Y") if date_from else "",
        "date_to": date_to.strftime("%d/%m/%Y") if date_to else "",
    })


@login_required
def cash_flow_view(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from = parse_eg_date(request.GET.get("from_text") or request.GET.get("from"))
    date_to = parse_eg_date(request.GET.get("to_text") or request.GET.get("to"))
    report = cash_flow(company, date_from=date_from, date_to=date_to)
    return render(request, "ledger/cash_flow.html", {
        "company": company, "report": report,
        "date_from": date_from.strftime("%d/%m/%Y") if date_from else "",
        "date_to": date_to.strftime("%d/%m/%Y") if date_to else "",
    })


@login_required
def aging_report(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    report = aging(company)
    return render(request, "ledger/aging.html", {"company": company, "report": report})


@login_required
def party_statement_view(request, party_name):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from = parse_eg_date(request.GET.get("from") or "") if request.GET.get("from") else None
    date_to = parse_eg_date(request.GET.get("to") or "") if request.GET.get("to") else None
    if (request.GET.get("from") and date_from is None) or (request.GET.get("to") and date_to is None):
        messages.error(request, "صيغة التاريخ غير صحيحة. استخدم يوم/شهر/سنة.")
        return redirect("party_statement", party_name=party_name)
    if date_from and date_to and date_from > date_to:
        messages.error(request, "تاريخ البداية بعد تاريخ النهاية.")
        return redirect("party_statement", party_name=party_name)

    statement = party_statement(company, party_name, date_from=date_from, date_to=date_to)
    if request.GET.get("format") == "csv":
        import csv

        from django.http import HttpResponse

        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="statement-{statement["closing"]}.csv"')
        response.write("\ufeff")
        writer = csv.writer(response)
        writer.writerow(["التاريخ", "البيان", "مدين", "دائن", "الرصيد"])
        writer.writerow(["", "رصيد افتتاحي", "", "", statement["opening"]])
        for row in statement["entries"]:
            writer.writerow([row["date"].strftime("%d/%m/%Y"), row["label"],
                             row["debit"], row["credit"], row["balance"]])
        writer.writerow(["", "إجمالي الفترة", statement["total_debit"],
                         statement["total_credit"], statement["closing"]])
        return response

    from apps.parties.models import Party

    from apps.ledger.print_templates import print_context

    party = Party.objects.filter(company=company, name=party_name).first()
    return render(request, "ledger/party_statement.html",
                  {**print_context(company, "statement"),
                   "company": company, "statement": statement, "party": party,
                   "report_date": date.today(),
                   "from_text": request.GET.get("from") or "",
                   "to_text": request.GET.get("to") or ""})


@login_required
def stock_list(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.stock.groups import filter_items, tree
    from apps.stock.models import Item, Warehouse

    group_filter = (request.GET.get("group") or "").strip()
    items = Item.objects.filter(company=company).select_related("group").order_by("code")
    try:
        items = filter_items(items, group_id=group_filter, company=company)
    except PostingError as exc:
        messages.error(request, exc.message)
        items = Item.objects.filter(company=company).select_related("group").order_by("code")
        group_filter = ""
    from apps.stock.uom import units_by_item

    groups = tree(company)
    return render(request, "ledger/stock_list.html",
                  {"company": company, "items": items, "groups": groups,
                   "units": units_by_item(company),
                   "group_filter": group_filter,
                   "warehouses": Warehouse.objects.filter(company=company),
                   "today": date.today()})


@login_required
@require_POST
def stock_adjust(request, item_id):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.stock.models import Item, Warehouse
    from apps.stock.posting import post_stock_difference
    from apps.stock.services import StockError, adjust

    item = get_object_or_404(Item, pk=item_id, company=company)
    warehouse = Warehouse.objects.filter(company=company, pk=request.POST.get("warehouse")).first()
    if warehouse is None:
        messages.error(request, "اختر مخزنًا صحيحًا.")
        return redirect("stock_list")
    posting_date = parse_eg_date(request.POST.get("posting_date_text")) or date.today()
    try:
        entry, value_change = adjust(
            company, item=item, warehouse=warehouse,
            counted_qty=request.POST.get("counted_qty") or "0", posting_date=posting_date,
            remarks=request.POST.get("remarks", "جرد"),
        )
        post_stock_difference(company, value_change=value_change, posting_date=posting_date,
                              voucher_id=f"COUNT-{item.code}", actor=request.user)
        messages.success(request, f"تم تسوية «{item.name}»: فرق الكمية {entry.qty_change} والقيمة {value_change}.")
    except StockError as exc:
        messages.error(request, exc.message)
    except (PostingError, PermissionDenied) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
    return redirect("stock_list")


@login_required
def bank_statement_list(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.ledger.models import BankStatement

    query = (request.GET.get("q") or "").strip()
    statements = BankStatement.objects.filter(company=company).select_related("bank_account").order_by("-id")
    if query:
        statements = statements.filter(Q(name__icontains=query) | Q(bank_account__name__icontains=query))
    page, qs_no_page = paginate(request, statements)
    return render(request, "ledger/bank_statements.html", {
        "company": company,
        "statements": page, "page_obj": page, "qs_no_page": qs_no_page, "q": query,
        "bank_accounts": Account.objects.filter(company=company, account_type="bank", is_group=False),
    })


def _parse_statement_lines(raw: str):
    """Parse ``dd/mm/yyyy | description | amount`` lines typed on the form."""
    from apps.core.dates import parse_eg_date

    lines, errors = [], []
    for index, row in enumerate(raw.splitlines(), start=1):
        row = row.strip()
        if not row:
            continue
        parts = [part.strip() for part in row.split("|")]
        if len(parts) < 3:
            errors.append(f"السطر {index}: التنسيق المطلوب تاريخ | وصف | مبلغ")
            continue
        when = parse_eg_date(parts[0])
        if when is None:
            errors.append(f"السطر {index}: تاريخ غير صالح «{parts[0]}»")
            continue
        try:
            amount = Decimal(parts[-1].replace(",", ""))
        except InvalidOperation:
            errors.append(f"السطر {index}: مبلغ غير صالح «{parts[-1]}»")
            continue
        lines.append({"date": when, "description": " | ".join(parts[1:-1]), "amount": amount})
    return lines, errors


@login_required
@require_POST
def bank_statement_create(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.ledger.reconciliation import auto_match, create_statement

    account = get_object_or_404(Account, pk=request.POST.get("bank_account"), company=company)
    period_start = parse_eg_date(request.POST.get("period_start"))
    period_end = parse_eg_date(request.POST.get("period_end"))
    if period_start is None or period_end is None:
        messages.error(request, "حدد تاريخ بداية ونهاية الكشف.")
        return redirect("bank_statement_list")
    lines, errors = _parse_statement_lines(request.POST.get("lines", ""))
    if errors:
        for error in errors:
            messages.error(request, error)
        return redirect("bank_statement_list")
    try:
        statement = create_statement(
            company, account, period_start, period_end,
            opening_balance=Decimal(request.POST.get("opening_balance") or "0"),
            closing_balance=Decimal(request.POST.get("closing_balance") or "0"),
            name=request.POST.get("name", ""), lines=lines,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("bank_statement_list")
    auto_match(statement)
    messages.success(request, "تم إنشاء الكشف ومطابقة السطور تلقائيًا.")
    return redirect("bank_statement_detail", pk=statement.pk)


@login_required
def bank_statement_detail(request, pk):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.ledger.models import BankStatement
    from apps.ledger.reconciliation import reconciliation

    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    return render(request, "ledger/bank_statement_detail.html", {
        "company": company, "statement": statement, "report": reconciliation(statement),
    })


@login_required
@require_POST
def bank_statement_match(request, pk):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.ledger.models import BankStatement
    from apps.ledger.reconciliation import auto_match

    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    matched = auto_match(statement)
    messages.success(request, f"تمت مطابقة {matched} سطرًا.")
    return redirect("bank_statement_detail", pk=statement.pk)

@login_required
def cost_center_list(request):
    """إعدادات مراكز التكلفة: إنشاء، إيقاف/تشغيل، ضبط الافتراضي، وحذف محمي."""
    from django.db.models import ProtectedError

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        center = CostCenter.objects.filter(company=company, pk=request.POST.get("id") or 0).first()
        if action == "create":
            name = (request.POST.get("name") or "").strip()
            parent_id = (request.POST.get("parent") or "").strip() or None
            if not name:
                messages.error(request, "اسم المركز مطلوب.")
            elif CostCenter.objects.filter(company=company, parent_id=parent_id, name=name).exists():
                messages.error(request, "يوجد مركز بنفس الاسم تحت نفس الأب.")
            else:
                CostCenter.objects.create(company=company, name=name, parent_id=parent_id)
                messages.success(request, f"أُنشئ المركز «{name}».")
        elif action == "toggle" and center is not None:
            center.is_active = not center.is_active
            center.save(update_fields=["is_active"])
            messages.success(request, ("فُعِّل " if center.is_active else "أُوقف ") + f"المركز «{center.name}».")
        elif action == "make_default" and center is not None:
            company.default_cost_center = center
            company.save(update_fields=["default_cost_center"])
            messages.success(request, f"«{center.name}» أصبح المركز الافتراضي.")
        elif action == "delete" and center is not None:
            try:
                center.delete()
                messages.success(request, f"حُذف المركز «{center.name}».")
            except ProtectedError:
                messages.error(request, "لا يمكن حذف مركز له حركة أو مراكز فرعية — أوقفه بدلًا من حذفه.")
        return redirect("cost_center_list")

    centers = _cost_center_options(company)
    return render(request, "ledger/cost_centers.html", {
        "company": company,
        "centers": centers,
        "default_id": company.default_cost_center_id,
    })


@login_required
def no_cost_center_report(request):
    """تقرير «سطور بلا مركز»: ما سبق إضافة العمود فقط، حتى يقرر المالك معالجته."""
    from apps.ledger.statements import lines_without_cost_center

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from = parse_eg_date(request.GET.get("from_text") or request.GET.get("from"))
    date_to = parse_eg_date(request.GET.get("to_text") or request.GET.get("to"))
    report = lines_without_cost_center(company, date_from=date_from, date_to=date_to)
    return render(request, "ledger/no_cost_center.html", {
        "company": company,
        "report": report,
        "date_from": date_from.strftime("%d/%m/%Y") if date_from else "",
        "date_to": date_to.strftime("%d/%m/%Y") if date_to else "",
    })

@login_required
def budget_list(request):
    """الموازنات: بند لكل (مركز تكلفة، حساب، فترة) — الخطة §٢٫٩."""
    from apps.core.models import AccountingPeriod
    from apps.ledger.models import Budget

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "create":
            period = AccountingPeriod.objects.filter(
                company=company, pk=request.POST.get("period") or 0).first()
            center = CostCenter.objects.filter(
                company=company, pk=request.POST.get("cost_center") or 0).first()
            account = Account.objects.filter(
                company=company, deleted_at__isnull=True, is_group=False,
                root_type__in=("income", "expense"), pk=request.POST.get("account") or 0).first()
            try:
                amount = Decimal((request.POST.get("amount") or "").replace(",", ""))
            except (InvalidOperation, TypeError):
                amount = Decimal("0")
            if not (period and center and account):
                messages.error(request, "اختر الفترة ومركز التكلفة وحسابًا فرعيًا من الإيراد أو المصروف.")
            elif amount <= 0:
                messages.error(request, "مبلغ الموازنة يجب أن يكون أكبر من صفر.")
            elif Budget.objects.filter(company=company, period=period, cost_center=center,
                                       account=account).exists():
                messages.error(request, "توجد موازنة لهذا الحساب في نفس المركز والفترة — عدّلها بدل تكرارها.")
            else:
                Budget.objects.create(company=company, period=period, cost_center=center,
                                      account=account, amount=amount, created_by=request.user)
                messages.success(request, f"أُضيفت موازنة {account.name_ar} بمبلغ {amount}.")
        elif action == "delete":
            Budget.objects.filter(company=company, pk=request.POST.get("id") or 0).delete()
            messages.success(request, "حُذفت بند الموازنة.")
        return redirect("budget_list")

    from apps.ledger.budgets import budget_progress

    periods = list(AccountingPeriod.objects.filter(company=company).order_by("-start_date"))
    rows = budget_progress(company, periods)
    return render(request, "ledger/budgets.html", {
        "company": company,
        "rows": rows,
        "over_count": sum(1 for row in rows if row["over_budget"]),
        "over_total": sum((row["overrun"] for row in rows if row["over_budget"]), Decimal("0")),
        "periods": periods,
        "cost_centers": [c for c in _cost_center_options(company) if c.is_active],
        "accounts": Account.objects.filter(company=company, deleted_at__isnull=True, is_group=False,
                                           root_type__in=("income", "expense")).order_by("code"),
    })


@login_required
def budget_report(request):
    """مقارنة الموازنة بالفعلي: بند، موازنة، فعلي، انحراف، نسبة."""
    from apps.core.models import AccountingPeriod
    from apps.ledger.budgets import budget_vs_actual

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    periods = list(AccountingPeriod.objects.filter(company=company).order_by("-start_date"))
    chosen = None
    raw = (request.GET.get("period") or "").strip()
    if raw:
        chosen = next((p for p in periods if str(p.id) == raw), None)
    if chosen is None:
        chosen = next((p for p in periods if p.status == "open"), None) or (periods[0] if periods else None)
    cost_center = _cost_center_choice(company, request)
    report = budget_vs_actual(company, [chosen] if chosen else [], cost_center=cost_center)
    return render(request, "ledger/budget_report.html", {
        "company": company,
        "report": report,
        "periods": periods,
        "period": chosen,
        "cost_center": cost_center,
        "cost_centers": _cost_center_options(company),
    })

@login_required
def variance_report(request):
    """تقرير الانحراف: تجاوزات المصروف مرتّبة، مع نقص الإيراد والمصروف بلا موازنة."""
    from apps.core.models import AccountingPeriod
    from apps.ledger.budgets import budget_vs_actual

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    periods = list(AccountingPeriod.objects.filter(company=company).order_by("-start_date"))
    chosen = None
    raw = (request.GET.get("period") or "").strip()
    if raw:
        chosen = next((p for p in periods if str(p.id) == raw), None)
    if chosen is None:
        chosen = next((p for p in periods if p.status == "open"), None) or (periods[0] if periods else None)
    cost_center = _cost_center_choice(company, request)
    only_over = (request.GET.get("only") or "") == "over"
    report = budget_vs_actual(company, [chosen] if chosen else [], cost_center=cost_center)
    return render(request, "ledger/variance_report.html", {
        "company": company,
        "report": report,
        "variance": report["variance"],
        "periods": periods,
        "period": chosen,
        "cost_center": cost_center,
        "cost_centers": _cost_center_options(company),
        "only_over": only_over,
    })


@login_required
def pos_screen(request):
    """نقطة البيع: وردية مفتوحة، بيع سريع، وتقفيل بمطابقة نقدية."""
    from apps.ledger.models import PaymentMethod, PosShift
    from apps.ledger.pos import open_shift, sell, shift_totals
    from apps.ledger.services import PostingError
    from apps.stock.models import Item, Warehouse

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    shift = (PosShift.objects.filter(company=company, user=request.user, status="open")
             .order_by("-id").first())

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "open":
            try:
                open_shift(company, user=request.user,
                           opening_cash=_decimal_or_zero(request.POST.get("opening_cash")))
                messages.success(request, "فُتحت الوردية. ابدأ البيع.")
            except PostingError as exc:
                messages.error(request, exc.message)
            return redirect("pos_screen")
        if action == "sale":
            if shift is None:
                messages.error(request, "لا وردية مفتوحة — افتح وردية قبل البيع.")
                return redirect("pos_screen")
            descriptions = request.POST.getlist("description[]")
            quantities = request.POST.getlist("quantity[]")
            prices = request.POST.getlist("unit_price[]")
            items = request.POST.getlist("item[]")
            lines = []
            for index, description in enumerate(descriptions):
                try:
                    quantity = _decimal_or_zero(quantities[index] if index < len(quantities) else "0")
                    unit_price = _decimal_or_zero(prices[index] if index < len(prices) else "0")
                except (InvalidOperation, TypeError):
                    messages.error(request, "صيغة الكمية أو السعر غير صحيحة.")
                    return redirect("pos_screen")
                item = None
                raw_item = items[index] if index < len(items) else ""
                if raw_item:
                    item = Item.objects.filter(company=company, pk=raw_item).first()
                if not description.strip() and quantity == 0 and unit_price == 0:
                    continue
                lines.append({"description": description, "quantity": quantity,
                              "unit_price": unit_price, "item": item})
            method = PaymentMethod.objects.filter(
                company=company, pk=request.POST.get("method") or 0).first()
            try:
                sale = sell(
                    company, shift, lines=lines, method=method,
                    tendered=_decimal_or_zero(request.POST.get("tendered")),
                    customer_name=(request.POST.get("customer_name") or "").strip(),
                    cost_center=CostCenter.objects.filter(
                        company=company, pk=request.POST.get("cost_center") or 0).first(),
                    warehouse=Warehouse.objects.filter(
                        company=company, pk=request.POST.get("warehouse") or 0).first(),
                    actor=request.user,
                )
            except PostingError as exc:
                messages.error(request, exc.message)
                return redirect("pos_screen")
            text = f"فاتورة {sale.invoice.doc_number} بمبلغ {sale.amount}."
            if sale.change_given:
                text += f" الباقي للعميل {sale.change_given}."
            messages.success(request, text)
            return redirect("pos_screen")
        if action == "close":
            if shift is None:
                messages.error(request, "لا وردية مفتوحة لتقفيلها.")
                return redirect("pos_screen")
            from apps.ledger.pos import close_shift

            try:
                closed = close_shift(shift, counted_cash=_decimal_or_zero(request.POST.get("counted_cash")),
                                     note=request.POST.get("note") or "", actor=request.user)
            except PostingError as exc:
                messages.error(request, exc.message)
                return redirect("pos_screen")
            messages.success(request, f"أُقفلت الوردية #{closed.pk} بفرق {closed.difference}.")
            return redirect("pos_screen")

    totals = shift_totals(shift) if shift is not None else None
    return render(request, "ledger/pos.html", {
        "company": company,
        "shift": shift,
        "totals": totals,
        "sales": shift.sales.select_related("invoice", "method").order_by("-id") if shift else [],
        "methods": PaymentMethod.objects.filter(company=company, is_active=True),
        "items": Item.objects.filter(company=company).order_by("name")[:200],
        "warehouses": Warehouse.objects.filter(company=company).order_by("name"),
        "cost_centers": [c for c in _cost_center_options(company) if c.is_active],
        "today": date.today(),
        "closed_shifts": PosShift.objects.filter(company=company, status="closed")
                                         .order_by("-id")[:5],
    })


@login_required
def recurring_invoice_list(request):
    """الفواتير المتكررة: إصدار تلقائي لما استحق، وإدارة القوالب."""
    from apps.ledger.models import RecurringInvoice, RecurringLine
    from apps.ledger.recurring import recurring_summary, run_due
    from apps.ledger.services import PostingError

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "create":
            name = (request.POST.get("name") or "").strip()
            customer = (request.POST.get("customer_name") or "").strip()
            start = parse_eg_date(request.POST.get("start_date_text") or "") or date.today()
            lines = []
            descriptions = request.POST.getlist("description[]")
            quantities = request.POST.getlist("quantity[]")
            prices = request.POST.getlist("unit_price[]")
            for index, description in enumerate(descriptions):
                quantity = _decimal_or_zero(quantities[index] if index < len(quantities) else "0")
                price = _decimal_or_zero(prices[index] if index < len(prices) else "0")
                if quantity <= 0 or price <= 0:
                    continue
                lines.append((description.strip() or "بند", quantity, price))
            if not (name and customer):
                messages.error(request, "اكتب اسم القالب واسم العميل.")
            elif not lines:
                messages.error(request, "أضف بندًا واحدًا على الأقل بكمية وسعر.")
            else:
                recurring = RecurringInvoice.objects.create(
                    company=company, name=name, customer_name=customer,
                    frequency=(request.POST.get("frequency") or "monthly"),
                    start_date=start, next_run_date=start,
                    auto_post=bool(request.POST.get("auto_post")),
                    created_by=request.user,
                )
                for index, (description, quantity, price) in enumerate(lines, start=1):
                    RecurringLine.objects.create(recurring=recurring, line_no=index,
                                                 description=description[:300],
                                                 quantity=quantity, unit_price=price)
                messages.success(request, f"أُنشئ القالب «{recurring.name}» — أول إصدار {start}.")
        elif action == "toggle":
            recurring = RecurringInvoice.objects.filter(
                company=company, pk=request.POST.get("id") or 0).first()
            if recurring is not None:
                recurring.is_active = not recurring.is_active
                recurring.save(update_fields=["is_active"])
                messages.success(request, "حُدِّثت حالة القالب.")
        elif action == "run":
            recurring = RecurringInvoice.objects.filter(
                company=company, pk=request.POST.get("id") or 0).first()
            if recurring is not None:
                from apps.ledger.recurring import issue_once

                try:
                    invoice = issue_once(recurring, run_date=date.today(), actor=request.user)
                except PostingError as exc:
                    messages.error(request, exc.message)
                else:
                    recurring.last_run_date = date.today()
                    recurring.created_count += 1
                    recurring.save(update_fields=["last_run_date", "created_count"])
                    messages.success(request, f"أُصدرت فاتورة {invoice.doc_number} بمبلغ {invoice.grand_total}.")
        return redirect("recurring_invoice_list")

    # إصدار تلقائي لما استحق: فتح الصفحة يكفي، و cron يشغّل نفس الدالة بلا تدخل
    issued = run_due(company=company, actor=request.user)
    if issued:
        messages.info(request, f"أُصدرت الفواتير المستحقة تلقائيًا: {len(issued)}.")
    return render(request, "ledger/recurring.html", {
        "company": company,
        "recurring": (RecurringInvoice.objects.filter(company=company)
                      .prefetch_related("lines").order_by("next_run_date", "id")),
        "summary": recurring_summary(company),
        "today": date.today(),
        "frequencies": RecurringInvoice.FREQUENCIES,
    })


@login_required
def print_settings(request):
    """هوية الطباعة وقوالبها: شعار واحد وملاحظات لكل نوع مستند."""
    from apps.ledger.models import PrintTemplate
    from apps.ledger.print_templates import brand_for, set_default

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    brand = brand_for(company)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "brand":
            brand.address = (request.POST.get("address") or "").strip()[:200]
            brand.phone = (request.POST.get("phone") or "").strip()[:40]
            brand.tax_number = (request.POST.get("tax_number") or "").strip()[:60]
            brand.footer_note = (request.POST.get("footer_note") or "").strip()[:200]
            accent = (request.POST.get("accent") or "").strip()
            brand.accent = accent if accent.startswith("#") and len(accent) in (4, 7) else ""
            if request.FILES.get("logo"):
                brand.logo = request.FILES["logo"]
            brand.save()
            messages.success(request, "حُفظت هوية الطباعة — الشعار يظهر في كل القوالب.")
        elif action == "remove_logo":
            brand.logo = ""
            brand.save(update_fields=["logo"])
            messages.success(request, "حُذف الشعار.")
        elif action == "template":
            name = (request.POST.get("name") or "").strip()
            doc_type = (request.POST.get("doc_type") or "invoice")
            if not name:
                messages.error(request, "اكتب اسم القالب.")
            elif PrintTemplate.objects.filter(company=company, doc_type=doc_type, name=name).exists():
                messages.error(request, "يوجد قالب بنفس الاسم لهذا النوع.")
            else:
                template = PrintTemplate.objects.create(
                    company=company, doc_type=doc_type, name=name[:80],
                    header_note=(request.POST.get("header_note") or "").strip()[:200],
                    footer_note=(request.POST.get("footer_note") or "").strip()[:200],
                    show_logo=bool(request.POST.get("show_logo")),
                )
                if request.POST.get("is_default"):
                    set_default(company, template)
                messages.success(request, f"أُضيف القالب «{template.name}».")
        elif action == "default":
            template = PrintTemplate.objects.filter(
                company=company, pk=request.POST.get("id") or 0).first()
            if template is not None:
                set_default(company, template)
                messages.success(request, f"«{template.name}» صار الافتراضي لـ{template.get_doc_type_display()}.")
        elif action == "delete":
            PrintTemplate.objects.filter(company=company, pk=request.POST.get("id") or 0).delete()
            messages.success(request, "حُذف القالب.")
        return redirect("print_settings")

    return render(request, "ledger/print_settings.html", {
        "company": company,
        "brand": brand,
        "templates": PrintTemplate.objects.filter(company=company).order_by("doc_type", "name"),
        "doc_types": PrintTemplate.DOC_TYPES,
    })


@login_required
def tax_template_list(request):
    """قوالب الضريبة: اسم ونسبة وحساب، وواحد افتراضي (الخطة §٢٫٩)."""
    from apps.ledger.models import TaxTemplate

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        template = TaxTemplate.objects.filter(company=company, pk=request.POST.get("id") or 0).first()
        if action == "create":
            name = (request.POST.get("name") or "").strip()
            try:
                rate = Decimal((request.POST.get("rate") or "").replace(",", ""))
            except (InvalidOperation, TypeError):
                rate = None
            account = Account.objects.filter(
                company=company, pk=request.POST.get("account") or 0).first()
            if not name:
                messages.error(request, "اسم القالب مطلوب.")
            elif rate is None or rate < 0 or rate > 100:
                messages.error(request, "النسبة يجب أن تكون بين ٠ و١٠٠.")
            elif TaxTemplate.objects.filter(company=company, name=name).exists():
                messages.error(request, "يوجد قالب بنفس الاسم.")
            else:
                created = TaxTemplate.objects.create(
                    company=company, name=name, rate=rate, account=account,
                    is_default=not TaxTemplate.objects.filter(company=company, is_default=True).exists(),
                )
                messages.success(request, f"أُضيف القالب «{created.name}» بنسبة {created.rate}%.")
        elif action == "make_default" and template is not None:
            with transaction.atomic():
                TaxTemplate.objects.filter(company=company, is_default=True).update(is_default=False)
                template.is_default = True
                template.save(update_fields=["is_default"])
            messages.success(request, f"«{template.name}» أصبح القالب الافتراضي للفواتير الجديدة.")
        elif action == "delete" and template is not None:
            try:
                template.delete()
                messages.success(request, "حُذف القالب.")
            except ProtectedError:
                messages.error(request, "القالب مستخدم في فواتير — لا يُحذف، غيّر نسبته بدلًا من ذلك.")
        return redirect("tax_template_list")

    return render(request, "ledger/tax_templates.html", {
        "company": company,
        "templates": TaxTemplate.objects.filter(company=company).select_related("account"),
        "accounts": Account.objects.filter(company=company, deleted_at__isnull=True, is_group=False,
                                           root_type__in=("liability", "asset")).order_by("code"),
        "standard_rate": (VAT_STANDARD_RATE * 100).normalize(),
    })

@login_required
def payment_method_list(request):
    """طرق الدفع: نقدي/بنك/محفظة/بطاقة/إنستاباي ولكل طريقة حساب مقابل (الخطة §٢٫٩)."""
    from apps.ledger.models import PaymentMethod

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        method = PaymentMethod.objects.filter(company=company, pk=request.POST.get("id") or 0).first()
        if action == "create":
            name = (request.POST.get("name") or "").strip()
            kind = (request.POST.get("kind") or "").strip()
            account = Account.objects.filter(company=company, deleted_at__isnull=True,
                                             is_group=False, pk=request.POST.get("account") or 0).first()
            if not name:
                messages.error(request, "اسم الطريقة مطلوب.")
            elif kind not in dict(PaymentMethod.KINDS):
                messages.error(request, "نوع الطريقة غير معروف.")
            elif account is None:
                messages.error(request, "لكل طريقة دفع حساب مقابل — اختر الحساب.")
            elif PaymentMethod.objects.filter(company=company, name=name).exists():
                messages.error(request, "يوجد طريقة بنفس الاسم.")
            else:
                PaymentMethod.objects.create(company=company, name=name, kind=kind, account=account)
                messages.success(request, f"أُضيفت طريقة «{name}».")
        elif action == "toggle" and method is not None:
            method.is_active = not method.is_active
            method.save(update_fields=["is_active"])
            messages.success(request, ("فُعِّلت " if method.is_active else "أُوقفت ") + f"«{method.name}».")
        elif action == "delete" and method is not None:
            try:
                method.delete()
                messages.success(request, "حُذفت الطريقة.")
            except ProtectedError:
                messages.error(request, "الطريقة مستخدمة في سندات — أوقفها بدل حذفها.")
        return redirect("payment_method_list")

    return render(request, "ledger/payment_methods.html", {
        "company": company,
        "methods": PaymentMethod.objects.filter(company=company).select_related("account"),
        "kinds": PaymentMethod.KINDS,
        "accounts": Account.objects.filter(company=company, deleted_at__isnull=True, is_group=False,
                                           account_type__in=("cash", "bank")).order_by("code"),
    })

@login_required
def sales_order_list(request):
    """طلبات العملاء: قائمة + إنشاء طلب ببنوده (الخطة §٢٫٩)."""
    from apps.ledger.models import SalesOrder
    from apps.ledger.sales_orders import create_order

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        typed = request.POST.get("order_date_text") or ""
        order_date = parse_eg_date(typed) if typed else date.today()
        if order_date is None:
            messages.error(request, "تاريخ الطلب غير صحيح. استخدم الصيغة يوم/شهر/سنة.")
            return redirect("sales_order_list")
        descriptions = request.POST.getlist("description[]")
        quantities = request.POST.getlist("quantity[]")
        prices = request.POST.getlist("unit_price[]")
        lines = []
        for index, description in enumerate(descriptions):
            try:
                quantity = Decimal((quantities[index] or "0").replace(",", ""))
                price = Decimal((prices[index] or "0").replace(",", ""))
            except (InvalidOperation, IndexError):
                messages.error(request, "صيغة الكمية أو السعر غير صحيحة.")
                return redirect("sales_order_list")
            if quantity == 0 and price == 0:
                continue
            lines.append({"description": description or "بند", "quantity": quantity, "unit_price": price})
        try:
            order = create_order(
                company,
                customer_name=(request.POST.get("customer_name") or "").strip(),
                order_date=order_date,
                lines=lines,
                cost_center=CostCenter.objects.filter(
                    company=company, pk=request.POST.get("cost_center") or 0).first(),
                actor=request.user,
            )
        except PostingError as exc:
            messages.error(request, exc.message)
            return redirect("sales_order_list")
        messages.success(request, f"حُفظ طلب العميل {order.doc_number} بمجموع {order.total}.")
        return redirect("sales_order_detail", pk=order.id)

    orders = (SalesOrder.objects.filter(company=company)
              .select_related("party", "invoice").order_by("-id"))
    return render(request, "ledger/sales_orders.html", {
        "company": company, "orders": orders[:100], "today": date.today(),
        "cost_centers": [c for c in _cost_center_options(company) if c.is_active],
    })


@login_required
def sales_order_detail(request, pk):
    from apps.ledger.models import SalesOrder

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    order = get_object_or_404(SalesOrder, pk=pk, company=company)
    return render(request, "ledger/sales_order_detail.html", {
        "company": company, "order": order, "lines": order.lines.select_related("item").order_by("line_no"),
    })


@login_required
@require_POST
def sales_order_confirm(request, pk):
    from apps.ledger.models import SalesOrder
    from apps.ledger.sales_orders import confirm_order

    company = _current_company(request)
    order = get_object_or_404(SalesOrder, pk=pk, company=company)
    try:
        confirm_order(order)
        messages.success(request, f"تأكيد الطلب {order.doc_number}.")
    except PostingError as exc:
        messages.error(request, exc.message)
    return redirect("sales_order_detail", pk=order.pk)


@login_required
@require_POST
def sales_order_convert(request, pk):
    from apps.ledger.models import SalesOrder
    from apps.ledger.sales_orders import convert_to_invoice

    company = _current_company(request)
    order = get_object_or_404(SalesOrder, pk=pk, company=company)
    try:
        invoice = convert_to_invoice(order, actor=request.user)
        messages.success(request, f"حُوِّل الطلب {order.doc_number} لفاتورة مسودة {invoice.doc_number or invoice.id}.")
        return redirect("invoice_detail", pk=invoice.pk)
    except (PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
        return redirect("sales_order_detail", pk=order.pk)

@login_required
def quote_list(request):
    """عروض الأسعار: قائمة + إنشاء عرض بصلاحية (الخطة §٢٫٩)."""
    from apps.ledger.models import SalesQuote
    from apps.ledger.quotes import create_quote

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        typed = request.POST.get("quote_date_text") or ""
        quote_date = parse_eg_date(typed) if typed else date.today()
        if quote_date is None:
            messages.error(request, "تاريخ العرض غير صحيح. استخدم الصيغة يوم/شهر/سنة.")
            return redirect("quote_list")
        try:
            days = int(request.POST.get("valid_days") or 14)
        except (TypeError, ValueError):
            days = 14
        descriptions = request.POST.getlist("description[]")
        quantities = request.POST.getlist("quantity[]")
        prices = request.POST.getlist("unit_price[]")
        lines = []
        for index, description in enumerate(descriptions):
            try:
                quantity = Decimal((quantities[index] or "0").replace(",", ""))
                price = Decimal((prices[index] or "0").replace(",", ""))
            except (InvalidOperation, IndexError):
                messages.error(request, "صيغة الكمية أو السعر غير صحيحة.")
                return redirect("quote_list")
            if quantity == 0 and price == 0:
                continue
            lines.append({"description": description or "بند", "quantity": quantity, "unit_price": price})
        try:
            quote = create_quote(
                company, customer_name=(request.POST.get("customer_name") or "").strip(),
                quote_date=quote_date, lines=lines,
                valid_until=quote_date + timedelta(days=max(days, 0)),
                actor=request.user,
            )
        except PostingError as exc:
            messages.error(request, exc.message)
            return redirect("quote_list")
        messages.success(request, f"حُفظ عرض السعر {quote.doc_number} صالحًا حتى {quote.valid_until:%d/%m/%Y}.")
        return redirect("quote_detail", pk=quote.id)

    quotes = SalesQuote.objects.filter(company=company).select_related("party", "order").order_by("-id")
    return render(request, "ledger/quotes.html", {
        "company": company, "quotes": quotes[:100], "today": date.today(),
    })


@login_required
def quote_detail(request, pk):
    from apps.ledger.models import SalesQuote

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.ledger.print_templates import print_context

    quote = get_object_or_404(SalesQuote, pk=pk, company=company)
    return render(request, "ledger/quote_detail.html", {
        "company": company, "quote": quote,
        "lines": quote.lines.select_related("item").order_by("line_no"),
        **print_context(company, "quote"),
    })


@login_required
@require_POST
def quote_convert(request, pk):
    from apps.ledger.models import SalesQuote
    from apps.ledger.quotes import convert_to_order

    company = _current_company(request)
    quote = get_object_or_404(SalesQuote, pk=pk, company=company)
    try:
        order = convert_to_order(quote, actor=request.user)
        messages.success(request, f"حُوِّل العرض {quote.doc_number} لطلب عميل {order.doc_number}.")
        return redirect("sales_order_detail", pk=order.pk)
    except PostingError as exc:
        messages.error(request, exc.message)
        return redirect("quote_detail", pk=quote.pk)

@login_required
def purchase_order_list(request):
    """طلبات الشراء: قائمة + إنشاء طلب لمورد (الخطة §٢٫٩)."""
    from apps.ledger.models import PurchaseOrder
    from apps.ledger.purchase_orders import create_purchase_order

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        typed = request.POST.get("order_date_text") or ""
        order_date = parse_eg_date(typed) if typed else date.today()
        if order_date is None:
            messages.error(request, "تاريخ الطلب غير صحيح. استخدم الصيغة يوم/شهر/سنة.")
            return redirect("purchase_order_list")
        descriptions = request.POST.getlist("description[]")
        quantities = request.POST.getlist("quantity[]")
        prices = request.POST.getlist("unit_price[]")
        lines = []
        for index, description in enumerate(descriptions):
            try:
                quantity = Decimal((quantities[index] or "0").replace(",", ""))
                price = Decimal((prices[index] or "0").replace(",", ""))
            except (InvalidOperation, IndexError):
                messages.error(request, "صيغة الكمية أو السعر غير صحيحة.")
                return redirect("purchase_order_list")
            if quantity == 0 and price == 0:
                continue
            lines.append({"description": description or "بند", "quantity": quantity, "unit_price": price})
        try:
            order = create_purchase_order(
                company, supplier_name=(request.POST.get("supplier_name") or "").strip(),
                order_date=order_date, lines=lines,
                cost_center=CostCenter.objects.filter(
                    company=company, pk=request.POST.get("cost_center") or 0).first(),
                actor=request.user,
            )
        except PostingError as exc:
            messages.error(request, exc.message)
            return redirect("purchase_order_list")
        messages.success(request, f"حُفظ طلب الشراء {order.doc_number} بمجموع {order.total}.")
        return redirect("purchase_order_detail", pk=order.id)

    orders = PurchaseOrder.objects.filter(company=company).select_related("party").order_by("-id")
    return render(request, "ledger/purchase_orders.html", {
        "company": company, "orders": orders[:100], "today": date.today(),
        "cost_centers": [c for c in _cost_center_options(company) if c.is_active],
    })


@login_required
def purchase_order_detail(request, pk):
    from apps.ledger.models import PurchaseOrder

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    order = get_object_or_404(PurchaseOrder, pk=pk, company=company)
    return render(request, "ledger/purchase_order_detail.html", {
        "company": company, "order": order,
        "lines": order.lines.select_related("item").order_by("line_no"),
    })


@login_required
@require_POST
def purchase_order_send(request, pk):
    from apps.ledger.models import PurchaseOrder
    from apps.ledger.purchase_orders import send_to_supplier

    company = _current_company(request)
    order = get_object_or_404(PurchaseOrder, pk=pk, company=company)
    try:
        send_to_supplier(order, actor=request.user)
        messages.success(request, f"أُرسل الطلب {order.doc_number} للمورد.")
    except PostingError as exc:
        messages.error(request, exc.message)
    return redirect("purchase_order_detail", pk=order.pk)


@login_required
def stock_receipt_list(request):
    """استلام بضاعة: قائمة + مستند استلام جديد (الخطة §٢٫٩)."""
    from apps.stock.models import Item, StockReceipt, Warehouse
    from apps.stock.receipts import create_receipt

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        typed = request.POST.get("receipt_date_text") or ""
        receipt_date = parse_eg_date(typed) if typed else date.today()
        if receipt_date is None:
            messages.error(request, "تاريخ الاستلام غير صحيح. استخدم الصيغة يوم/شهر/سنة.")
            return redirect("stock_receipt_list")
        items = request.POST.getlist("item[]")
        qtys = request.POST.getlist("qty[]")
        rates = request.POST.getlist("rate[]")
        uoms = request.POST.getlist("uom[]")
        lines = []
        for index, item_id in enumerate(items):
            if not item_id:
                continue
            try:
                qty = Decimal((qtys[index] or "0").replace(",", ""))
                rate = Decimal((rates[index] or "0").replace(",", ""))
            except (InvalidOperation, IndexError):
                messages.error(request, "صيغة الكمية أو السعر غير صحيحة.")
                return redirect("stock_receipt_list")
            if qty == 0:
                continue
            uom = (uoms[index] if index < len(uoms) else "") or ""
            lines.append({"item_id": item_id, "qty": qty, "rate": rate, "uom": uom})
        warehouse = Warehouse.objects.filter(company=company, is_default=True).first() \
            or Warehouse.objects.filter(company=company).first()
        if warehouse is None:
            messages.error(request, "لا يوجد مخزن. أضف مخزنًا أولًا.")
            return redirect("stock_receipt_list")
        cleaned = []
        for line in lines:
            item = Item.objects.filter(company=company, pk=line["item_id"]).first()
            if item is None:
                messages.error(request, "صنف غير معروف في هذا المستند.")
                return redirect("stock_receipt_list")
            cleaned.append({"item": item, "warehouse": warehouse, "qty": line["qty"],
                            "rate": line["rate"], "uom": line.get("uom", "")})
        try:
            receipt = create_receipt(
                company, receipt_date=receipt_date, lines=cleaned,
                supplier_name=(request.POST.get("supplier_name") or "").strip(),
                cost_center=CostCenter.objects.filter(
                    company=company, pk=request.POST.get("cost_center") or 0).first(),
                actor=request.user,
            )
        except PostingError as exc:
            messages.error(request, exc.message)
            return redirect("stock_receipt_list")
        messages.success(request, f"حُفظ مستند الاستلام {receipt.doc_number} بمجموع {receipt.total}.")
        return redirect("stock_receipt_detail", pk=receipt.id)

    from apps.stock.models import UomFactor
    from apps.stock.uom import units_by_item

    receipts = StockReceipt.objects.filter(company=company).select_related("party").order_by("-id")
    items = Item.objects.filter(company=company).order_by("code")[:200]
    uom_options = sorted({name for units in units_by_item(company).values() for name, _ in units})
    return render(request, "ledger/stock_receipts.html", {
        "company": company, "receipts": receipts[:100], "today": date.today(),
        "items": items, "uom_options": uom_options,
        "warehouses": Warehouse.objects.filter(company=company),
        "cost_centers": [c for c in _cost_center_options(company) if c.is_active],
    })


@login_required
def stock_receipt_detail(request, pk):
    from apps.stock.models import StockReceipt

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    receipt = get_object_or_404(StockReceipt, pk=pk, company=company)
    return render(request, "ledger/stock_receipt_detail.html", {
        "company": company, "receipt": receipt, "today": date.today(),
        "lines": receipt.lines.select_related("item", "warehouse").order_by("line_no"),
    })


@login_required
@require_POST
def stock_receipt_post(request, pk):
    from apps.stock.models import StockReceipt
    from apps.stock.receipts import post_receipt

    company = _current_company(request)
    receipt = get_object_or_404(StockReceipt, pk=pk, company=company)
    try:
        _, total = post_receipt(receipt, actor=request.user)
        from django.urls import reverse

        from apps.core.notifications import notify

        notify(receipt.company, kind="receipt",
               title=f"استُلمت بضاعة على {receipt.doc_number}",
               body=f"{receipt.supplier_name} — {total} {receipt.company.currency_code}",
               url=reverse("stock_receipt_detail", args=[receipt.id]))
        messages.success(request, f"رُحّل الاستلام {receipt.doc_number}: المخزون زاد بـ {total} "
                                  f"والالتزام على «بضاعة مستلمة لم تُفوتر».")
    except PostingError as exc:
        messages.error(request, exc.message)
    return redirect("stock_receipt_detail", pk=receipt.pk)


@login_required
@require_POST
def stock_receipt_invoice(request, pk):
    from apps.stock.models import StockReceipt
    from apps.stock.receipts import invoice_receipt

    company = _current_company(request)
    receipt = get_object_or_404(StockReceipt, pk=pk, company=company)
    typed = request.POST.get("invoice_date_text") or ""
    invoice_date = parse_eg_date(typed) if typed else date.today()
    if invoice_date is None:
        messages.error(request, "تاريخ الفاتورة غير صحيح. استخدم الصيغة يوم/شهر/سنة.")
        return redirect("stock_receipt_detail", pk=receipt.pk)
    try:
        vat = Decimal((request.POST.get("vat_amount") or "0").replace(",", ""))
    except InvalidOperation:
        messages.error(request, "صيغة الضريبة غير صحيحة.")
        return redirect("stock_receipt_detail", pk=receipt.pk)
    try:
        invoice_receipt(receipt, invoice_number=(request.POST.get("invoice_number") or "").strip(),
                        invoice_date=invoice_date, vat_amount=vat, actor=request.user)
        messages.success(request, f"سُجّلت فاتورة المورد على {receipt.doc_number}: الالتزام انتقل "
                                  f"من «بضاعة مستلمة لم تُفوتر» إلى الموردين بلا ازدواج.")
    except PostingError as exc:
        messages.error(request, exc.message)
    return redirect("stock_receipt_detail", pk=receipt.pk)


@login_required
def item_group_list(request):
    """تصنيفات الأصناف: شجرة + إنشاء تصنيف تحت أب (الخطة §٢٫٩)."""
    from apps.stock.groups import create_group, tree
    from apps.stock.models import Item, ItemGroup

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        parent = ItemGroup.objects.filter(company=company,
                                          pk=request.POST.get("parent") or 0).first()
        try:
            group = create_group(company, name=request.POST.get("name") or "", parent=parent)
        except PostingError as exc:
            messages.error(request, exc.message)
            return redirect("item_group_list")
        messages.success(request, f"أُضيف التصنيف «{group.name}».")
        return redirect("item_group_list")

    counts = {}
    for row in ItemGroup.objects.filter(company=company).values("id"):
        counts[row["id"]] = 0
    for group_id in Item.objects.filter(company=company, group__isnull=False).values_list(
            "group_id", flat=True):
        counts[group_id] = counts.get(group_id, 0) + 1
    return render(request, "ledger/item_groups.html", {
        "company": company, "groups": tree(company), "counts": counts,
        "uncategorized": Item.objects.filter(company=company, group__isnull=True).count(),
    })


@login_required
@require_POST
def stock_item_group(request, item_id):
    """تحديد تصنيف صنف من شاشة المخزون."""
    from django.urls import reverse

    from apps.stock.groups import set_item_group
    from apps.stock.models import Item, ItemGroup

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    item = get_object_or_404(Item, pk=item_id, company=company)
    group = ItemGroup.objects.filter(company=company, pk=request.POST.get("group") or 0).first()
    try:
        set_item_group(item, group)
        messages.success(request, f"صُنّف «{item.name}» تحت «{group.name}»." if group
                         else f"أُزيل تصنيف «{item.name}».")
    except PostingError as exc:
        messages.error(request, exc.message)
    back = request.POST.get("back") or ""
    return redirect(f"{reverse('stock_list')}?group={back}" if back else reverse("stock_list"))


@login_required
def uom_list(request):
    """وحدات القياس: معامل تحويل كل وحدة إلى وحدة أساس الصنف (الخطة §٢٫٩)."""
    from apps.stock.models import Item
    from apps.stock.uom import add_factor, units_by_item

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        item = Item.objects.filter(company=company, pk=request.POST.get("item") or 0).first()
        if item is None:
            messages.error(request, "اختر صنفًا من أصناف المنشأة.")
            return redirect("uom_list")
        try:
            factor = add_factor(item, name=request.POST.get("name") or "",
                                factor=request.POST.get("factor") or "0")
        except PostingError as exc:
            messages.error(request, exc.message)
            return redirect("uom_list")
        messages.success(request, f"أُضيفت الوحدة «{factor.name}» للصنف «{item.name}» "
                                  f"بمعامل {factor.factor}.")
        return redirect("uom_list")

    items = Item.objects.filter(company=company).order_by("code")
    return render(request, "ledger/uoms.html", {
        "company": company, "items": items[:200], "units": units_by_item(company),
    })


@login_required
def reorder_report(request):
    """«أصناف هتنقص»: الأصناف عند حد إعادة الطلب أو تحته (الخطة §٢٫٩)."""
    from apps.stock.models import Item
    from apps.stock.reorder import set_level, summary

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        item = Item.objects.filter(company=company, pk=request.POST.get("item") or 0).first()
        if item is None:
            messages.error(request, "اختر صنفًا من أصناف المنشأة.")
            return redirect("reorder_report")
        try:
            set_level(item, level=request.POST.get("level") or "0",
                      qty=request.POST.get("qty") or "0")
        except PostingError as exc:
            messages.error(request, exc.message)
            return redirect("reorder_report")
        messages.success(request, f"حُدّد حد إعادة الطلب للصنف «{item.name}» عند "
                                  f"{item.reorder_level} {item.uom}.")
        return redirect("reorder_report")

    report = summary(company)
    return render(request, "ledger/reorder_report.html", {
        "company": company, "rows": report["rows"], "count": report["count"],
        "total_value": report["total_value"], "today": date.today(),
        "items": Item.objects.filter(company=company).order_by("code")[:200],
    })


@login_required
def variant_list(request):
    """متغيرات الأصناف: مقاس/لون، وكل متغير برصيده (الخطة §٢٫٩)."""
    from apps.stock.models import Item
    from apps.stock.variants import add_attribute, create_variant, template_candidates, variant_summary

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        template = Item.objects.filter(company=company, pk=request.POST.get("template") or 0).first()
        if template is None:
            messages.error(request, "اختر قالب صنف من أصناف المنشأة.")
            return redirect("variant_list")
        attributes = (request.POST.get("attributes") or "").strip()
        try:
            if attributes:
                for name in attributes.split(","):
                    add_attribute(company, name=name)
            variant = create_variant(template, label=request.POST.get("label") or "",
                                     attributes=attributes)
        except PostingError as exc:
            messages.error(request, exc.message)
            return redirect("variant_list")
        messages.success(request, f"أُضيف المتغير «{variant.label}» للصنف «{template.name}» "
                                  f"بكود {variant.item.code}.")
        return redirect("variant_list")

    return render(request, "ledger/variants.html", {
        "company": company, "templates": template_candidates(company)[:200],
        "variants": variant_summary(company),
    })


@login_required
def asset_list(request):
    """الأصول الثابتة: إضافة أصل وترحيل إهلاك شهر (الخطة §٢٫٩، الموجة ٢)."""
    from apps.ledger.assets import create_asset, monthly_amount, schedule
    from apps.ledger.models import FixedAsset

    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        start = parse_eg_date(request.POST.get("start_date_text") or "") or date.today()
        try:
            asset = create_asset(
                company, name=request.POST.get("name") or "",
                cost=request.POST.get("cost") or "0",
                salvage_value=request.POST.get("salvage_value") or "0",
                life_months=request.POST.get("life_months") or "0",
                start_date=start,
                post_purchase=bool(request.POST.get("post_purchase")),
                actor=request.user,
            )
        except PostingError as exc:
            messages.error(request, exc.message)
            return redirect("asset_list")
        messages.success(request, f"أُضيف الأصل «{asset.name}» بكود {asset.code} "
                                  f"وإهلاك شهري {monthly_amount(asset)}.")
        return redirect("asset_list")

    assets = FixedAsset.objects.filter(company=company).order_by("code")
    rows = [{"asset": asset, "monthly": monthly_amount(asset),
             "schedule": schedule(asset, months=3)} for asset in assets]
    return render(request, "ledger/assets.html", {
        "company": company, "rows": rows, "today": date.today(),
        "current_period": f"{date.today():%Y-%m}",
    })


@login_required
@require_POST
def asset_depreciate(request, pk):
    from apps.ledger.assets import post_depreciation
    from apps.ledger.models import FixedAsset

    company = _current_company(request)
    asset = get_object_or_404(FixedAsset, pk=pk, company=company)
    try:
        entry = post_depreciation(asset, period=request.POST.get("period") or "",
                                  actor=request.user)
        messages.success(request, f"رُحّل إهلاك {entry.period} للأصل «{asset.name}» "
                                  f"بقيمة {entry.amount}.")
    except PostingError as exc:
        messages.error(request, exc.message)
    return redirect("asset_list")
