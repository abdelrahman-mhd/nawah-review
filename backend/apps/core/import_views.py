"""شاشة استيراد العملاء والأصناف: رفع ← معاينة ← تنفيذ (الخطة §٤٫٢)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from apps.core.importing import ImportError_, commit, read_table, validate
from apps.core.models import ImportBatch

MAX_BYTES = 5 * 1024 * 1024  # ٥ ميجابايت: يكفي آلاف السطور


def _company(request):
    from apps.core.models import Company, Membership

    company_id = request.session.get("company_id")
    if company_id:
        membership = Membership.objects.filter(user=request.user, company_id=company_id, is_active=True).first()
        if membership:
            return membership.company
    membership = Membership.objects.filter(user=request.user, is_active=True).first()
    return membership.company if membership else None


@login_required
def import_start(request):
    company = _company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        action = (request.POST.get("action") or "preview").strip()

        if action == "commit":
            batch = ImportBatch.objects.filter(company=company, pk=request.POST.get("batch") or 0).first()
            if batch is None:
                messages.error(request, "دفعة الاستيراد غير موجودة.")
                return redirect("import_start")
            if batch.status == "done":
                messages.info(request, "هذه الدفعة استُوردت بالفعل.")
                return redirect("import_start")
            created = commit(company, batch.kind, batch.rows_json)
            batch.status = "done"
            batch.created_rows = created
            batch.save(update_fields=["status", "created_rows"])
            messages.success(
                request,
                f"استُورد {created} سطرًا من {batch.get_kind_display()} — "
                f"{batch.error_rows} سطرًا لم يُستورد بسبب أخطاء موضّحة.",
            )
            return redirect("import_start")

        upload = request.FILES.get("file")
        kind = (request.POST.get("kind") or "parties").strip()
        if upload is None:
            messages.error(request, "اختر ملفًا أولًا.")
            return redirect("import_start")
        if upload.size > MAX_BYTES:
            messages.error(request, "حجم الملف أكبر من ٥ ميجابايت — قسّمه إلى ملفين.")
            return redirect("import_start")
        if kind not in dict(ImportBatch.KINDS):
            messages.error(request, "نوع الاستيراد غير معروف.")
            return redirect("import_start")
        try:
            rows, _ = read_table(upload.name, upload.read())
        except ImportError_ as exc:
            messages.error(request, str(exc))
            return redirect("import_start")
        if not rows:
            messages.error(request, "الملف لا يحتوي سطورًا بعد صف العناوين.")
            return redirect("import_start")

        valid, errors = validate(company, kind, rows)
        batch = ImportBatch.objects.create(
            company=company, kind=kind, filename=upload.name[:200],
            total_rows=len(rows), valid_rows=len(valid), error_rows=len(errors),
            rows_json=valid, errors_json=errors, created_by=request.user,
        )
        return render(request, "core/import.html", {
            "company": company, "batch": batch, "kinds": ImportBatch.KINDS,
            "preview": True,
        })

    return render(request, "core/import.html", {
        "company": company, "kinds": ImportBatch.KINDS,
        "recent": ImportBatch.objects.filter(company=company)[:10],
    })
