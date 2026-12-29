"""شاشات الفاتورة: إنشاء، تعديل مسودة، حذف مسودة، ونسخة جديدة.

حساب الإجماليات والضريبة والخصم كله في `create_invoice` — الملف ده للفورم
والتحقق الشكلي فقط، فمفيش أي منطق محاسبي مكرر هنا.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.dates import parse_eg_date
from apps.ledger.invoicing import create_invoice
from apps.ledger.models import CostCenter, Invoice, InvoiceLine, InvoiceTax, TaxTemplate
from apps.ledger.services import PostingError
from apps.ledger.views import _cost_center_options, _current_company


class InvoiceFormError(Exception):
    """خطأ في بيانات الفاتورة، بيتعرض للمستخدم كرسالة."""


def _rows(invoice=None, minimum=3):
    rows = []
    if invoice is not None:
        for line in invoice.lines.order_by("line_no"):
            rows.append({
                "description": line.description,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "item_id": line.item_id,
                "warehouse_id": line.warehouse_id,
            })
    while len(rows) < minimum:
        rows.append({"description": "", "quantity": "", "unit_price": "",
                     "item_id": None, "warehouse_id": None})
    return rows


def _warehouses(company):
    from apps.stock.models import Warehouse

    return list(Warehouse.objects.filter(company=company).order_by("-is_default", "name"))


def _form_context(company, invoice=None):
    from apps.parties.models import Party
    from apps.stock.models import Item

    warehouses = _warehouses(company)
    default_warehouse = next((w for w in warehouses if w.is_default), warehouses[0] if warehouses else None)
    return {
        "company": company,
        "today": date.today(),
        "cost_centers": [c for c in _cost_center_options(company) if c.is_active],
        "tax_templates": TaxTemplate.objects.filter(company=company),
        "invoice": invoice,
        "rows": _rows(invoice),
        "items": Item.objects.filter(company=company).order_by("code"),
        "warehouses": warehouses,
        "default_warehouse": default_warehouse,
        "parties": Party.objects.filter(company=company, is_active=True).order_by("name"),
    }


def _parse(request, company):
    """(تاريخ الترحيل، السطور، باقي بيانات الفاتورة) من الفورم."""
    typed = request.POST.get("posting_date_text") or request.POST.get("posting_date") or ""
    posting_date = parse_eg_date(typed) if typed else date.today()
    if posting_date is None:
        raise InvoiceFormError("تاريخ الفاتورة غير صحيح. استخدم الصيغة يوم/شهر/سنة.")
    from apps.parties.models import Party
    from apps.stock.models import Item, Warehouse

    descriptions = request.POST.getlist("description[]")
    quantities = request.POST.getlist("quantity[]")
    prices = request.POST.getlist("unit_price[]")
    item_ids = request.POST.getlist("item[]")
    warehouse_ids = request.POST.getlist("warehouse[]")
    fallback_warehouse = Warehouse.objects.filter(
        company=company, pk=request.POST.get("warehouse") or 0).first()
    if fallback_warehouse is None:
        fallback_warehouse = Warehouse.objects.filter(company=company, is_default=True).first()
    items_by_id = {str(i.pk): i for i in Item.objects.filter(
        company=company, pk__in=[x for x in item_ids if x])}
    warehouses_by_id = {str(w.pk): w for w in Warehouse.objects.filter(
        company=company, pk__in=[x for x in warehouse_ids if x])}
    party = Party.objects.filter(company=company, pk=request.POST.get("party") or 0).first()
    lines = []
    for index, description in enumerate(descriptions):
        raw_quantity = (quantities[index] if index < len(quantities) else "") or "0"
        raw_price = (prices[index] if index < len(prices) else "") or "0"
        try:
            quantity = Decimal(raw_quantity.replace(",", ""))
            unit_price = Decimal(raw_price.replace(",", ""))
        except (InvalidOperation, IndexError):
            raise InvoiceFormError("صيغة الكمية أو السعر غير صحيحة.")
        if quantity == 0 or unit_price == 0:
            continue
        if quantity < 0 or unit_price < 0:
            raise InvoiceFormError("الكمية والسعر مينفعش يكونوا سالبين.")
        item = items_by_id.get(item_ids[index]) if index < len(item_ids) else None
        warehouse = warehouses_by_id.get(warehouse_ids[index]) if index < len(warehouse_ids) else None
        if item is not None:
            if warehouse is None:
                warehouse = fallback_warehouse
            if item.is_stock_item and warehouse is None:
                raise InvoiceFormError(
                    f"«{item.name}» صنف مخزون — لازم تحدد المخزن اللي البضاعة هتخرج منه."
                )
        else:
            warehouse = None
        lines.append({"description": description or (item.name if item else "بند"),
                      "quantity": quantity, "unit_price": unit_price,
                      "item": item, "warehouse": warehouse})
    if not lines:
        raise InvoiceFormError("الفاتورة بلا سطور.")
    typed_name = (request.POST.get("customer_name") or "").strip()
    extras = {
        "customer_name": typed_name or (party.name if party else "") or "عميل نقدي",
        "party": party,
        "posting_date": posting_date,
        "lines": lines,
        "kind": (request.POST.get("kind") or "sales"),
        "cost_center": CostCenter.objects.filter(
            company=company, pk=request.POST.get("cost_center") or 0).first(),
        "tax_template": TaxTemplate.objects.filter(
            company=company, pk=request.POST.get("tax_template") or 0).first(),
    }
    return extras


@login_required
def invoice_create(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    if request.method == "POST":
        try:
            data = _parse(request, company)
            invoice = create_invoice(company, actor=request.user, **data)
        except (InvoiceFormError, PostingError) as error:
            messages.error(request, getattr(error, "message", str(error)))
            return render(request, "ledger/invoice_form.html", _form_context(company))
        messages.info(request, f"حُفظت الفاتورة كمسودة بمبلغ {invoice.grand_total}. اعتمدها لتدخل الدفتر.")
        return redirect("invoice_list")

    return render(request, "ledger/invoice_form.html", _form_context(company))


@login_required
def invoice_edit(request, pk):
    """تعديل مسودة فاتورة. المعتمدة مينفعش تتعدّل — ليها مرتجع أو إلغاء."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    invoice = get_object_or_404(Invoice, pk=pk, company=company)
    if invoice.status != "draft":
        messages.error(request, "الفاتورة دي معتمدة، مينفعش تتعدّل. اعمل مرتجع أو إلغاء.")
        return redirect("invoice_list")

    if request.method == "POST":
        try:
            data = _parse(request, company)
            create_invoice(company, actor=request.user, invoice=invoice, **data)
        except (InvoiceFormError, PostingError) as error:
            messages.error(request, getattr(error, "message", str(error)))
            return render(request, "ledger/invoice_form.html", _form_context(company, invoice))
        messages.success(request, "تم تحديث المسودة وإعادة حساب الإجماليات.")
        return redirect("invoice_list")

    return render(request, "ledger/invoice_form.html", _form_context(company, invoice))


@login_required
@require_POST
def invoice_delete(request, pk):
    """حذف مسودة فاتورة بس. المعتمدة بتتشال بمرتجع أو إلغاء، مش بحذف."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    invoice = get_object_or_404(Invoice, pk=pk, company=company)
    if invoice.status != "draft":
        messages.error(request, "الفاتورة دي معتمدة، مينفعش تتحذف. اعمل مرتجع أو إلغاء.")
        return redirect("invoice_list")
    label = invoice.doc_number or f"#{invoice.pk}"
    InvoiceTax.objects.filter(invoice=invoice).delete()
    InvoiceLine.objects.filter(invoice=invoice).delete()
    invoice.delete()
    messages.success(request, f"تم حذف مسودة الفاتورة {label}.")
    return redirect("invoice_list")


@login_required
@require_POST
def invoice_duplicate(request, pk):
    """نسخة جديدة كمسودة من أي فاتورة — مفيدة للفواتير المتكررة."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    source = get_object_or_404(Invoice, pk=pk, company=company)
    lines = [
        {"description": line.description, "quantity": line.quantity,
         "unit_price": line.unit_price, "discount_percent": line.discount_percent,
         "tax_rate": line.tax_rate, "item": line.item, "warehouse": line.warehouse}
        for line in source.lines.order_by("line_no")
    ]
    if not lines:
        messages.error(request, "الفاتورة الأصلية بلا سطور، مفيش حاجة تتنسخ.")
        return redirect("invoice_list")
    try:
        copy = create_invoice(
            company, customer_name=source.customer_name, posting_date=date.today(),
            lines=lines, kind=source.kind, party=source.party,
            discount_type=source.discount_type, discount_value=source.discount_value,
            discount_on=source.discount_on, prices_include_tax=source.prices_include_tax,
            round_to_egp=source.round_to_egp, cost_center=source.cost_center,
            tax_template=source.tax_template, actor=request.user,
        )
    except PostingError as error:
        messages.error(request, error.message)
        return redirect("invoice_list")
    messages.success(request, f"تم إنشاء نسخة مسودة من الفاتورة {source.doc_number or source.pk}.")
    return redirect("invoice_edit", pk=copy.pk)
