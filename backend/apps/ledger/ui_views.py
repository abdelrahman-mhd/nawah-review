"""شاشات العرض للمستندات: تفصيل الفاتورة، المرتجع، تخصيص السندات، دليل الحسابات.

كل ما في هذا الملف عرض وربط فقط. لا منطق محاسبي هنا: الشاشات تنادي
الخدمات القائمة (post_invoice, return_invoice, post_payment, allocate)
كما هي دون أي تعديل عليها.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import Account
from apps.accounts.services import AccountError, archive_account, has_entries, save_account
from apps.core.approvals import ApprovalRequired
from apps.core.dates import parse_eg_date
from apps.core.models import AuditLog
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied

from apps.core.permissions import PermissionDenied, has_permission
from apps.ledger.allocation import AllocationError, invoice_remaining
from apps.ledger.invoicing import post_invoice
from apps.ledger.models import GLEntry, Invoice, PaymentAllocation
from apps.ledger.payments import post_payment
from apps.ledger.returns import remaining_total, return_invoice
from apps.ledger.services import PostingError
from apps.ledger.views import _current_company

RETURN_REASONS = [
    ("actual", "مرتجع فعلي"),
    ("discount", "خصم لاحق"),
    ("price_error", "خطأ تسعير"),
    ("cancel", "إلغاء"),
]


def _money(raw, default=Decimal("0")):
    text = (raw or "").replace(",", "").strip()
    if not text:
        return default
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


@login_required
def invoice_detail_page(request, pk):
    """صفحة المستند: رأس + شريط أفعال + بنود + ملخص + دفعات + سجل."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    invoice = get_object_or_404(Invoice, pk=pk, company=company)
    if request.method == "POST" and request.POST.get("action") == "custom":
        from apps.core.custom_fields_ui import save_invoice_values

        result = save_invoice_values(request, company, invoice)
        if result["errors"]:
            for message in result["errors"]:
                messages.error(request, message)
        else:
            messages.success(request, "تم حفظ الحقول المخصصة.")
        return redirect("invoice_detail", pk=invoice.pk)
    lines = list(invoice.lines.order_by("line_no"))
    subtotal = sum((line.amount for line in lines), Decimal("0"))
    allocations = list(
        PaymentAllocation.objects.filter(invoice=invoice)
        .select_related("payment")
        .order_by("-payment__posting_date", "-payment_id")
    )
    paid = sum((a.amount for a in allocations), Decimal("0"))
    audit = list(
        AuditLog.objects.filter(
            company=company, entity_type__icontains="invoice", entity_id=str(invoice.pk)
        ).order_by("-created_at")[:8]
    )
    from apps.ledger.installments import default_term, schedule_summary

    return render(request, "ledger/invoice_detail.html", {
        "company": company,
        "invoice": invoice,
        "schedule": schedule_summary(invoice),
        "default_term": default_term(company),
        "lines": lines,
        "subtotal": subtotal,
        "allocations": allocations,
        "paid": paid,
        "remaining": invoice_remaining(invoice),
        "returnable": remaining_total(invoice),
        "audit": audit,
        "custom_fields": _invoice_custom_fields(company, invoice),
    })


def _invoice_custom_fields(company, invoice):
    from apps.core.custom_fields import values_for

    return values_for(company, "invoice", invoice.id)


@login_required
def invoice_return_page(request, pk):
    """مرتجع/إشعار دائن: بنود الأصل بكميات، سبب إلزامي، وملخص أثر قبل التنفيذ."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    invoice = get_object_or_404(Invoice, pk=pk, company=company)
    lines = list(invoice.lines.order_by("line_no"))
    returnable = remaining_total(invoice)

    if request.method == "POST":
        amount = _money(request.POST.get("amount"))
        reason_key = request.POST.get("reason") or ""
        reason = dict(RETURN_REASONS).get(reason_key, "")
        posting_date = parse_eg_date(request.POST.get("posting_date_text") or "") or date.today()
        line_quantities = []
        for key, value in request.POST.items():
            if not key.startswith("qty_"):
                continue
            line_id = key[4:]
            if not line_id.isdigit():
                continue
            qty = _money(value)
            if qty is None:
                line_quantities = None
                break
            if qty > 0:
                line_quantities.append((int(line_id), qty))
        if amount is None:
            messages.error(request, "مبلغ المرتجع غير صحيح.")
        elif not reason:
            messages.error(request, "اختر سبب المرتجع قبل الحفظ.")
        else:
            try:
                posting = return_invoice(
                    invoice, amount=None if line_quantities else amount,
                    lines=line_quantities or None,
                    posting_date=posting_date,
                    reason=reason, actor=request.user,
                    request_id=request.headers.get("X-Request-ID", ""),
                )
                messages.success(
                    request,
                    f"تم إنشاء المرتجع على {invoice.doc_number} بمبلغ {amount} — ترحيل #{posting.id}.",
                )
                return redirect("invoice_detail", pk=invoice.pk)
            except (PostingError, PermissionDenied, ApprovalRequired) as exc:
                messages.error(request, getattr(exc, "message", str(exc)))

    line_rows = [
        {"line": line, "available": max(Decimal(line.quantity or 0) - Decimal(line.returned_qty or 0),
                                        Decimal("0"))}
        for line in lines
    ]
    return render(request, "ledger/invoice_return.html", {
        "company": company,
        "invoice": invoice,
        "lines": lines,
        "line_rows": line_rows,
        "returnable": returnable,
        "reasons": RETURN_REASONS,
        "today": date.today(),
    })


def _open_invoices(company, party=""):
    """الفواتير المرحّلة التي ما زال عليها متبقٍ، مع المتبقي محسوبًا لكل واحدة."""
    qs = (
        Invoice.objects.filter(company=company, status__in=("posted", "partially_returned"))
        .annotate(allocated=Sum("allocations__amount"))
        .order_by("posting_date", "id")
    )
    if party:
        qs = qs.filter(customer_name=party)
    rows = []
    for inv in qs:
        remaining = (
            Decimal(inv.grand_total or 0)
            - Decimal(inv.returned_total or 0)
            - Decimal(inv.allocated or 0)
        )
        if remaining > 0:
            rows.append({"invoice": inv, "remaining": remaining})
    return rows


@login_required
def payment_alloc_page(request):
    """سند قبض/صرف يوزَّع على عدة فواتير، والمتبقي غير المخصص ظاهر دائمًا."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        amount = _money(request.POST.get("amount"))
        kind = request.POST.get("kind") or "receipt"
        party_name = (request.POST.get("party_name") or "").strip()
        posting_date = parse_eg_date(request.POST.get("posting_date_text") or "") or date.today()
        allocations = []
        for key, value in request.POST.items():
            if not key.startswith("alloc_"):
                continue
            invoice_id = key[6:]
            if not invoice_id.isdigit():
                continue
            part = _money(value)
            if part is None:
                allocations = None
                break
            if part <= 0:
                continue
            invoice = Invoice.objects.filter(pk=int(invoice_id), company=company).first()
            if invoice is None:
                continue
            allocations.append((invoice, part))

        if amount is None or amount <= 0:
            messages.error(request, "مبلغ السند يجب أن يكون أكبر من صفر.")
        elif allocations is None:
            messages.error(request, "أحد مبالغ التخصيص غير صحيح.")
        elif not allocations:
            messages.error(request, "خصّص مبلغًا على فاتورة واحدة على الأقل — المبلغ لا يُترك معلقًا.")
        else:
            try:
                payment = post_payment(
                    company, posting_date=posting_date, amount=amount, kind=kind,
                    party_name=party_name, allocations=allocations, actor=request.user,
                    request_id=request.headers.get("X-Request-ID", ""),
                )
                allocated = sum((a for _, a in allocations), Decimal("0"))
                messages.success(
                    request,
                    f"تم ترحيل السند {payment.doc_number} بمبلغ {payment.amount} — "
                    f"مخصص {allocated}، غير مخصص {Decimal(payment.amount) - allocated}.",
                )
                return redirect("payment_list")
            except (PostingError, PermissionDenied, ApprovalRequired, AllocationError) as exc:
                messages.error(request, getattr(exc, "message", str(exc)))
        return redirect("payment_alloc")

    invoices = _open_invoices(company)
    parties = sorted({row["invoice"].customer_name for row in invoices})
    return render(request, "ledger/payment_alloc.html", {
        "company": company,
        "invoices": invoices,
        "parties": parties,
        "today": date.today(),
    })


@login_required
def accounts_tree(request):
    """دليل الحسابات: شجرة تُقرأ، ورصيد لكل حساب، مع بحث يُبقي الآباء ظاهرة."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    today = date.today()
    d_from = parse_eg_date(request.GET.get("from_text") or "") or date(today.year, 1, 1)
    d_to = parse_eg_date(request.GET.get("to_text") or "") or date(today.year, 12, 31)
    query = (request.GET.get("q") or "").strip()

    accounts = list(
        Account.objects.filter(company=company, deleted_at__isnull=True).order_by("code")
    )
    sums = (
        GLEntry.objects.filter(
            company=company, posting_date__gte=d_from, posting_date__lte=d_to
        )
        .values("account_id")
        .annotate(dr=Sum("debit"), cr=Sum("credit"))
    )
    own = {}
    for row in sums:
        own[row["account_id"]] = Decimal(row["dr"] or 0) - Decimal(row["cr"] or 0)

    children = {}
    for acc in accounts:
        children.setdefault(acc.parent_id, []).append(acc)

    totals = {}

    def subtree(acc):
        if acc.id in totals:
            return totals[acc.id]
        value = own.get(acc.id, Decimal("0"))
        for child in children.get(acc.id, []):
            value += subtree(child)
        totals[acc.id] = value
        return value

    for acc in accounts:
        subtree(acc)

    rows = []
    for acc in accounts:
        total = totals.get(acc.id, Decimal("0"))
        rows.append({
            "acc": acc,
            "indent": min(acc.depth, 4) * 16,
            "own": own.get(acc.id, Decimal("0")),
            "total": total,
            "debit": total if total > 0 else Decimal("0"),
            "credit": -total if total < 0 else Decimal("0"),
            "balance": abs(total),
        })
    # الإجماليات من الحسابات العليا بس (قبل فلتر البحث)، عشان ما تتكررش.
    roots = [row for row in rows if row["acc"].parent_id is None]
    total_debit = sum((row["debit"] for row in roots), Decimal("0"))
    total_credit = sum((row["credit"] for row in roots), Decimal("0"))

    if query:
        needle = query.lower()
        keep = set()
        for acc in accounts:
            if needle in acc.code.lower() or needle in acc.name_ar.lower():
                keep.add(acc.id)
                parts = (acc.path or "").strip("/").split("/")
                for part in parts:
                    if part.isdigit():
                        keep.add(int(part))
                parent = acc.parent
                while parent is not None:
                    keep.add(parent.id)
                    parent = parent.parent
        rows = [row for row in rows if row["acc"].id in keep]

    return render(request, "ledger/accounts_tree.html", {
        "company": company,
        "rows": rows,
        "q": query,
        "from_text": d_from.strftime("%d/%m/%Y"),
        "to_text": d_to.strftime("%d/%m/%Y"),
        "total_debit": total_debit,
        "total_credit": total_credit,
        "total_balance": total_debit - total_credit,
    })


# --------------------------------------------------------------------------
# الخزينة: كشوف البنك، المطابقة، التسوية
# --------------------------------------------------------------------------
import csv
import io

from django.db import transaction
from django.views.decorators.http import require_POST, require_http_methods

from apps.ledger.models import BankStatement, BankStatementLine
from apps.ledger.reconciliation import _unmatched_entries, auto_match, reconciliation


def _bank_entries(statement, window_days=7):
    """Bank-account GL entries around the period, with the amount already netted."""
    from datetime import timedelta

    start = statement.period_start - timedelta(days=window_days)
    end = statement.period_end + timedelta(days=window_days)
    return list(
        GLEntry.objects.filter(
            company_id=statement.company_id, account_id=statement.bank_account_id,
            posting_date__gte=start, posting_date__lte=end,
        ).select_related("posting").order_by("posting_date", "id")
    )


def _candidates(line, entries, taken):
    """Up to three suggested entries for a statement line, with a confidence score."""
    out = []
    line_amount = Decimal(line.amount or 0)
    for entry in entries:
        if entry.id in taken:
            continue
        book_amount = Decimal(entry.debit or 0) - Decimal(entry.credit or 0)
        if abs(book_amount - line_amount) > Decimal("0.01"):
            continue
        gap = abs((entry.posting_date - line.transaction_date).days)
        if gap == 0:
            score = 100
        elif gap <= 2:
            score = 85
        elif gap <= 7:
            score = 60
        else:
            continue
        out.append({"entry": entry, "score": score, "gap": gap})
    out.sort(key=lambda item: (-item["score"], item["gap"], item["entry"].id))
    return out[:3]


@login_required
def bank_list_page(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statements = list(
        BankStatement.objects.filter(company=company).select_related("bank_account")
    )
    rows = []
    for statement in statements:
        report = reconciliation(statement)
        rows.append({"statement": statement, "report": report})
    return render(request, "ledger/bank_statements.html", {
        "company": company,
        "rows": rows,
        "bank_accounts": Account.objects.filter(
            company=company, account_type="bank", is_group=False, deleted_at__isnull=True
        ),
        "today": date.today(),
    })


@login_required
def bank_detail_page(request, pk):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    report = reconciliation(statement)
    lines = list(statement.lines.select_related("matched_entry", "matched_entry__posting"))
    entries = _bank_entries(statement)
    taken = {line.matched_entry_id for line in lines if line.matched_entry_id}
    rows = []
    for line in lines:
        rows.append({
            "line": line,
            "candidates": [] if line.matched_entry_id else _candidates(line, entries, taken),
            "debit": line.amount if line.amount > 0 else Decimal("0"),
            "credit": -line.amount if line.amount < 0 else Decimal("0"),
        })
    debit_total = sum((row["debit"] for row in rows), Decimal("0"))
    credit_total = sum((row["credit"] for row in rows), Decimal("0"))
    return render(request, "ledger/bank_statement_detail.html", {
        "company": company,
        "statement": statement,
        "report": report,
        "rows": rows,
        "debit_total": debit_total,
        "credit_total": credit_total,
        "unmatched_count": report["line_count"] - report["matched_count"],
    })


@login_required
@require_POST
def bank_line_match(request, pk, line_id):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    line = get_object_or_404(BankStatementLine, pk=line_id, statement=statement)
    entry_id = request.POST.get("entry_id") or ""
    entry = GLEntry.objects.filter(
        pk=entry_id, company=company, account_id=statement.bank_account_id
    ).first() if entry_id.isdigit() else None
    if entry is None:
        messages.error(request, "اختر قيدًا من القائمة قبل المطابقة.")
    elif line.matched_entry_id:
        messages.error(request, "السطر مطابق بالفعل — ألغِ المطابقة أولًا.")
    elif BankStatementLine.objects.filter(matched_entry=entry).exists():
        messages.error(request, "هذا القيد مطابق لسطر آخر بالفعل.")
    else:
        from django.utils import timezone

        line.matched_entry = entry
        line.matched_at = timezone.now()
        line.save(update_fields=["matched_entry", "matched_at"])
        messages.success(request, f"تمت مطابقة السطر «{line.description}» بالقيد #{entry.posting_id}.")
    return redirect("bank_statement_detail", pk=statement.pk)


@login_required
@require_POST
def bank_line_unmatch(request, pk, line_id):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    line = get_object_or_404(BankStatementLine, pk=line_id, statement=statement)
    if line.matched_entry_id is None:
        messages.error(request, "السطر غير مطابق أصلًا.")
    else:
        line.matched_entry = None
        line.matched_at = None
        line.save(update_fields=["matched_entry", "matched_at"])
        messages.success(request, "أُلغيت مطابقة السطر — السطر رجع لقائمة غير المطابق.")
    return redirect("bank_statement_detail", pk=statement.pk)


@login_required
@require_POST
def bank_import_csv(request, pk):
    """Import statement lines from a CSV file; duplicates on (date, amount, reference) are skipped."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    upload = request.FILES.get("file")
    if upload is None:
        messages.error(request, "اختر ملف CSV أولًا.")
        return redirect("bank_statement_detail", pk=statement.pk)
    try:
        raw = upload.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        messages.error(request, "الملف ليس UTF-8 — أعد تصديره بترميز UTF-8.")
        return redirect("bank_statement_detail", pk=statement.pk)

    reader = csv.reader(io.StringIO(raw))
    existing = {
        (line.transaction_date, Decimal(line.amount or 0), (line.reference or "").strip())
        for line in statement.lines.all()
    }
    created, skipped, errors = 0, 0, []
    to_create = []
    for index, row in enumerate(reader, start=1):
        if not row or not any(cell.strip() for cell in row):
            continue
        cells = [cell.strip() for cell in row]
        if index == 1 and not cells[0][:1].isdigit():
            continue  # header row
        if len(cells) < 3:
            errors.append(f"السطر {index}: الأعمدة المطلوبة تاريخ، وصف، مبلغ.")
            continue
        when = parse_eg_date(cells[0])
        if when is None:
            errors.append(f"السطر {index}: تاريخ غير صالح «{cells[0]}».")
            continue
        amount = _money(cells[2])
        if amount is None:
            errors.append(f"السطر {index}: مبلغ غير صالح «{cells[2]}».")
            continue
        reference = cells[3] if len(cells) > 3 else ""
        key = (when, amount, reference)
        if key in existing:
            skipped += 1
            continue
        existing.add(key)
        to_create.append(BankStatementLine(
            statement=statement, transaction_date=when, description=cells[1],
            reference=reference, amount=amount,
        ))
        created += 1

    if to_create:
        with transaction.atomic():
            BankStatementLine.objects.bulk_create(to_create)
    for error in errors[:5]:
        messages.error(request, error)
    messages.success(
        request, f"استيراد: أُضيف {created} سطرًا، وتُخطّي {skipped} مكررًا."
    )
    return redirect("bank_statement_detail", pk=statement.pk)


# --------------------------------------------------------------------------
# الأطراف والتقارير
# --------------------------------------------------------------------------
from django.db.models import Max, Q
from django.http import HttpResponse

from apps.ledger.aging import aging as build_aging, party_statement
from apps.ledger.cashflow import cash_flow as build_cash_flow
from apps.ledger.reports import sales_report as build_sales_report
from apps.ledger.services import trial_balance as build_trial_balance
from apps.parties.models import Party
from apps.ledger.paging import paginate


def _party_balances(company):
    """Open receivable/payable per party name, plus the overdue share."""
    sales = {row["party"]: row for row in build_aging(company)["rows"]}
    purchases = {row["party"]: row for row in build_aging(company, kind="purchase")["rows"]}
    labels = build_aging(company)["labels"]
    first_bucket = labels[0] if labels else ""
    return sales, purchases, first_bucket


@login_required
def party_list_page(request, forced_role=None):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    query = (request.GET.get("q") or "").strip()
    show_all = request.GET.get("all") == "1"
    role = (forced_role or request.GET.get("role") or "").strip()
    if role not in ("customer", "supplier"):
        role = ""

    parties = Party.objects.filter(company=company)
    if role:
        parties = parties.filter(kind__in=[role, "both"])
    if not show_all:
        parties = parties.filter(is_active=True)
    if query:
        condition = Q(name__icontains=query) | Q(tax_id__icontains=query)
        try:
            from apps.core.crypto import blind_index

            condition |= Q(phone_hash=blind_index(query))
        except Exception:  # phone search is a bonus, not a requirement
            pass
        parties = parties.filter(condition)

    page, qs_no_page = paginate(request, parties.order_by("name"))
    sales, purchases, first_bucket = _party_balances(company)
    last_move = {
        row["customer_name"]: row["last"]
        for row in Invoice.objects.filter(company=company)
        .values("customer_name").annotate(last=Max("posting_date"))
    }

    rows = []
    for party in page:
        sale = sales.get(party.name)
        purchase = purchases.get(party.name)
        receivable = sale["total"] if sale else Decimal("0")
        payable = purchase["total"] if purchase else Decimal("0")
        overdue = (receivable - sale["buckets"].get(first_bucket, Decimal("0"))) if sale else Decimal("0")
        usage = None
        available = None
        if party.credit_limit:
            usage = (receivable / party.credit_limit * Decimal("100")).quantize(Decimal("1"))
            available = party.credit_limit - receivable
        rows.append({
            "party": party,
            "receivable": receivable,
            "payable": payable,
            "net": receivable - payable,
            "overdue": overdue,
            "usage": usage,
            "available": available,
            "last_move": last_move.get(party.name),
        })

    return render(request, "ledger/party_list.html", {
        "company": company,
        "rows": rows,
        "page_obj": page,
        "qs_no_page": qs_no_page,
        "q": query,
        "show_all": show_all,
        "role": role,
        "forced_role": forced_role or "",
    })


@login_required
def supplier_list_page(request):
    """مدخل تطبيق المشتريات: شاشة الأطراف بفلتر الموردين."""
    return party_list_page(request, forced_role="supplier")


@login_required
def party_profile_page(request, pk):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    party = get_object_or_404(Party, pk=pk, company=company)
    statement = party_statement(company, party.name)
    invoices = list(
        Invoice.objects.filter(company=company, customer_name=party.name).order_by("-posting_date", "-id")[:12]
    )
    sales, purchases, first_bucket = _party_balances(company)
    sale = sales.get(party.name)
    receivable = sale["total"] if sale else Decimal("0")
    overdue = (receivable - sale["buckets"].get(first_bucket, Decimal("0"))) if sale else Decimal("0")
    oldest = None
    if sale and sale.get("invoices"):
        oldest = max(sale["invoices"], key=lambda item: item["days"])
    usage = None
    remaining_credit = None
    if party.credit_limit:
        usage = (receivable / party.credit_limit * Decimal("100")).quantize(Decimal("1"))
        remaining_credit = party.credit_limit - receivable
    phone = ""
    try:
        phone = party.phone or ""
    except Exception:
        phone = ""
    masked = f"•••• {phone[-4:]}" if len(phone) >= 4 else ""
    return render(request, "ledger/party_profile.html", {
        "company": company,
        "party": party,
        "statement": statement,
        "invoices": invoices,
        "receivable": receivable,
        "overdue": overdue,
        "oldest": oldest,
        "usage": usage,
        "remaining_credit": remaining_credit,
        "masked_phone": masked,
        "today": date.today(),
    })


def _csv_response(rows, filename):
    """CSV for Excel: UTF-8 with BOM, comma separated, numbers without thousands separators."""
    import csv as _csv

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\ufeff")
    writer = _csv.writer(response)
    for row in rows:
        writer.writerow(row)
    return response


def _period(request):
    date_from = parse_eg_date(request.GET.get("from_text") or request.GET.get("from"))
    date_to = parse_eg_date(request.GET.get("to_text") or request.GET.get("to"))
    return date_from, date_to


def _plain(value):
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    return value


@login_required
def export_trial_balance(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from, date_to = _period(request)
    from apps.ledger.views import _cost_center_choice

    report = build_trial_balance(company, date_from=date_from, date_to=date_to,
                                 cost_center=_cost_center_choice(company, request))
    rows = [["الكود", "الحساب", "افتتاحي", "مدين", "دائن", "ختامي"]]
    for row in report["rows"]:
        rows.append([row["account__code"], row["account__name_ar"], _plain(row["opening"]),
                     _plain(row["debit"]), _plain(row["credit"]), _plain(row["closing"])])
    rows.append(["", "الإجمالي", _plain(report["opening_total"]), _plain(report["total_debit"]),
                 _plain(report["total_credit"]), _plain(report["closing_total"])])
    return _csv_response(rows, "trial-balance.csv")


@login_required
def export_income_statement(request):
    from apps.ledger.statements import income_statement
    from apps.ledger.views import _statement_period

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from, date_to = _statement_period(company, request)
    from apps.ledger.views import _cost_center_choice

    report = income_statement(company, date_from, date_to,
                              cost_center=_cost_center_choice(company, request))
    rows = [["القسم", "الكود", "الحساب", "المبلغ"]]

    def dump(section, label):
        for row in section["rows"]:
            rows.append([label, row["code"], ("  " * row["level"]) + row["name"], _plain(row["amount"])])
        rows.append([label, "", "إجمالي " + label, _plain(section["total"])])

    dump(report["revenue"], "الإيراد")
    dump(report["cogs"], "تكلفة البضاعة المباعة")
    rows.append(["", "", "إجمالي الربح", _plain(report["gross_profit"])])
    dump(report["opex"], "المصروفات التشغيلية")
    rows.append(["", "", "صافي الربح", _plain(report["net_profit"])])
    return _csv_response(rows, "income-statement.csv")


@login_required
def export_balance_sheet(request):
    from apps.core.dates import parse_eg_date
    from apps.ledger.statements import balance_sheet

    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    as_of = parse_eg_date(request.GET.get("to_text") or request.GET.get("to"))
    if as_of is None:
        from datetime import date as _date

        as_of = _date.today()
    report = balance_sheet(company, as_of)
    rows = [["القسم", "الكود", "الحساب", "المبلغ"]]

    def dump(section, label):
        for row in section["rows"]:
            rows.append([label, row["code"], ("  " * row["level"]) + row["name"], _plain(row["amount"])])
        rows.append([label, "", "إجمالي " + label, _plain(section["total"])])

    dump(report["assets"], "الأصول")
    dump(report["liabilities"], "الالتزامات")
    dump(report["equity"], "حقوق الملكية")
    rows.append(["", "", "ربح الفترة (غير مُقفل)", _plain(report["profit_derived"])])
    rows.append(["", "", "إجمالي الالتزامات وحقوق الملكية", _plain(report["total_liabilities_equity"])])
    rows.append(["", "", "الفرق", _plain(report["difference"])])
    return _csv_response(rows, "balance-sheet.csv")


@login_required
def export_aging(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    kind = request.GET.get("kind") or "sales"
    report = build_aging(company, kind=kind)
    labels = report["labels"]
    rows = [["الطرف"] + labels + ["الإجمالي"]]
    for row in report["rows"]:
        rows.append([row["party"]] + [_plain(row["buckets"].get(label, Decimal("0"))) for label in labels]
                    + [_plain(row["total"])])
    return _csv_response(rows, f"aging-{kind}.csv")


@login_required
def export_sales(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    date_from, date_to = _period(request)
    report = build_sales_report(company, date_from=date_from, date_to=date_to)
    rows = [["الطرف", "عدد الفواتير", "الصافي", "الضريبة", "الإجمالي", "المرتجع"]]
    for row in report["rows"]:
        rows.append([row["customer_name"], row["count"], _plain(row["net"] or 0), _plain(row["vat"] or 0),
                     _plain(row["gross"] or 0), _plain(row["returned"] or 0)])
    totals = report["totals"]
    rows.append(["الإجمالي", totals.get("count", 0), _plain(totals.get("net", 0)),
                 _plain(totals.get("vat", 0)), _plain(totals.get("gross", 0)),
                 _plain(totals.get("returned", 0))])
    return _csv_response(rows, "sales.csv")


@login_required
def party_statement_page(request, party_name):
    """كشف الطرف كما يُرسل للعميل: ترويسة المنشأة، رصيد تراكمي، ورصيد ختامي."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    raw_from = (request.GET.get("from") or "").strip()
    raw_to = (request.GET.get("to") or "").strip()
    date_from = parse_eg_date(raw_from) if raw_from else None
    date_to = parse_eg_date(raw_to) if raw_to else None
    if (raw_from and date_from is None) or (raw_to and date_to is None):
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
        response["Content-Disposition"] = 'attachment; filename="party-statement.csv"'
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

    party = Party.objects.filter(company=company, name=party_name).first()
    return render(request, "ledger/party_statement.html", {
        "company": company,
        "statement": statement,
        "party": party,
        "report_date": date.today(),
        "from_text": raw_from,
        "to_text": raw_to,
    })


@login_required
@require_POST
def bank_line_exclude(request, pk, line_id):
    """Exclude a statement line from matching (no delete): it stays visible but is not counted."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    line = get_object_or_404(BankStatementLine, pk=line_id, statement=statement)
    if line.matched_entry_id:
        messages.error(request, "لا يمكن استبعاد سطر مطابق — ألغِ المطابقة أولًا.")
    else:
        line.is_excluded = True
        line.exclude_reason = (request.POST.get("reason") or "مستبعد يدويًا").strip()[:120]
        line.save(update_fields=["is_excluded", "exclude_reason"])
        messages.success(request, f"استُبعد السطر «{line.description}» — لا يدخل نسبة المطابقة.")
    return redirect("bank_statement_detail", pk=statement.pk)


@login_required
@require_POST
def bank_line_include(request, pk, line_id):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    line = get_object_or_404(BankStatementLine, pk=line_id, statement=statement)
    line.is_excluded = False
    line.exclude_reason = ""
    line.save(update_fields=["is_excluded", "exclude_reason"])
    messages.success(request, "رجع السطر إلى قائمة المطابقة.")
    return redirect("bank_statement_detail", pk=statement.pk)


@login_required
@require_POST
def bank_line_reconcile(request, pk, line_id):
    """تسوية سطر بلا مستند: عمولة بنك · فرق تقريب · أو تعليم للمراجعة بلا قيد."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    statement = get_object_or_404(BankStatement, pk=pk, company=company)
    line = get_object_or_404(BankStatementLine, pk=line_id, statement=statement)
    kind = request.POST.get("kind") or "fee"
    try:
        from apps.ledger.reconciliation import RECONCILE_KINDS, reconcile_line

        posting = reconcile_line(
            line, kind, actor=request.user,
            request_id=request.headers.get("X-Request-ID", ""),
            note=request.POST.get("note") or "",
        )
        if posting is None:
            messages.success(request, f"عُلّم السطر «{line.description}» للمراجعة بلا قيد.")
        else:
            messages.success(
                request,
                f"تمت التسوية ({RECONCILE_KINDS[kind]}) بقيد #{posting.id} بمبلغ {abs(line.amount)}.",
            )
    except (PostingError, PermissionDenied, ApprovalRequired) as exc:
        messages.error(request, getattr(exc, "message", str(exc)))
    return redirect("bank_statement_detail", pk=statement.pk)

@login_required
def export_cash_flow(request):
    """التدفق النقدي كاملًا: كل قسم وبنوده، ثم صافي التدفق والخزينة الافتتاحية والختامية."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.ledger.cashflow import cash_flow

    date_from, date_to = _period(request)
    report = cash_flow(company, date_from=date_from, date_to=date_to)
    rows = [["القسم", "الكود", "البند", "المبلغ"]]
    for section in report["sections"]:
        for row in section["rows"]:
            rows.append([section["label"], row["code"], row["name"], _plain(row["amount"])])
        rows.append([section["label"], "", "إجمالي القسم", _plain(section["total"])])
    rows.append(["", "", "صافي التدفق", _plain(report["net_change"])])
    rows.append(["", "", "نقدية افتتاحية", _plain(report["opening_cash"])])
    rows.append(["", "", "نقدية ختامية", _plain(report["closing_cash"])])
    return _csv_response(rows, "cash-flow.csv")


@login_required
def export_variance(request):
    """الانحراف: الموازنة مقابل الفعلي لكل حساب، مع نوع الفرق صريحًا (تجاوز/وفر)."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.core.models import AccountingPeriod
    from apps.ledger.budgets import budget_vs_actual
    from apps.ledger.views import _cost_center_choice

    periods = list(AccountingPeriod.objects.filter(company=company).order_by("-start_date"))
    chosen = None
    raw = (request.GET.get("period") or "").strip()
    if raw:
        chosen = next((p for p in periods if str(p.id) == raw), None)
    if chosen is None:
        chosen = next((p for p in periods if p.status == "open"), None) or (periods[0] if periods else None)
    report = budget_vs_actual(company, [chosen] if chosen else [],
                              cost_center=_cost_center_choice(company, request))
    rows = [["الكود", "الحساب", "الموازنة", "الفعلي", "الفرق", "النوع", "النسبة %"]]
    for row in report["rows"]:
        rows.append([row["code"], row["name"], _plain(row["budget"]), _plain(row["actual"]),
                     _plain(row.get("gap_amount") or 0), row.get("gap_label") or "",
                     _plain(row["variance_pct"]) if row["variance_pct"] is not None else ""])
    return _csv_response(rows, "variance.csv")


@login_required
def export_party_statement(request, party_name):
    """كشف حساب الطرف كما يراه العميل، بنفس أرقام الشاشة."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    from apps.ledger.aging import party_statement

    raw_from = (request.GET.get("from") or "").strip()
    raw_to = (request.GET.get("to") or "").strip()
    date_from = parse_eg_date(raw_from) if raw_from else None
    date_to = parse_eg_date(raw_to) if raw_to else None
    statement = party_statement(company, party_name, date_from=date_from, date_to=date_to)
    rows = [["التاريخ", "البيان", "مدين", "دائن", "الرصيد"]]
    if statement.get("opening"):
        rows.append(["", "رصيد افتتاحي", "", "", _plain(statement["opening"])])
    for entry in statement["entries"]:
        rows.append([entry.get("date") or "", entry.get("label") or "",
                     _plain(entry.get("debit") or 0), _plain(entry.get("credit") or 0),
                     _plain(entry.get("balance") or 0)])
    rows.append(["", "الرصيد الختامي", _plain(statement.get("total_debit") or 0),
                 _plain(statement.get("total_credit") or 0), _plain(statement.get("balance") or 0)])
    return _csv_response(rows, f"statement-{party_name}.csv")


# --------------------------------------------------------------------------
# شجرة الحسابات: إضافة، تعديل، وأرشفة
# --------------------------------------------------------------------------


def _account_groups(company, exclude=None):
    groups = Account.objects.filter(company=company, is_group=True, deleted_at__isnull=True)
    if exclude is not None:
        groups = groups.exclude(pk=exclude.pk)
    return groups.order_by("code")


@login_required
@require_http_methods(["GET", "POST"])
def account_form(request, account_id=None):
    """إضافة حساب جديد أو تعديل حساب قائم."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    can_edit = has_permission(request.user, company, "settings.edit")
    if not can_edit:
        raise DjangoPermissionDenied("تعديل دليل الحسابات يحتاج صلاحية تعديل الإعدادات.")

    account = None
    if account_id:
        account = get_object_or_404(Account, company=company, pk=account_id,
                                    deleted_at__isnull=True)

    if request.method == "POST":
        try:
            saved = save_account(company, request.POST, account)
            messages.success(request, f"تم حفظ الحساب «{saved.code} — {saved.name_ar}».")
            return redirect("accounts_tree")
        except AccountError as error:
            messages.error(request, error.message)

    return render(request, "ledger/account_form.html", {
        "company": company,
        "account": account,
        "groups": _account_groups(company, exclude=account),
        "root_types": Account.ROOT_TYPES,
        "account_types": Account.ACCOUNT_TYPES,
        "posted": bool(account and account.pk and has_entries(account)),
    })


@login_required
@require_POST
def account_archive(request, account_id):
    """أرشفة حساب — بترفض لو عليه حركة أو أبناء."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    if not has_permission(request.user, company, "settings.edit"):
        raise DjangoPermissionDenied("أرشفة حساب تحتاج صلاحية تعديل الإعدادات.")
    account = get_object_or_404(Account, company=company, pk=account_id, deleted_at__isnull=True)
    try:
        archive_account(account)
        messages.success(request, f"تم أرشفة الحساب «{account.code} — {account.name_ar}».")
    except AccountError as error:
        messages.error(request, error.message)
    return redirect("accounts_tree")
