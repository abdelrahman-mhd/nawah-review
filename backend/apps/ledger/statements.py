"""القوائم المالية: قائمة الدخل والميزانية العمومية — تُبنى من الدفتر نفسه.

Provenance: original code. لا جدول جديد ولا رقم محسوب مسبقًا: كل رقم هنا تجميع
مختلف لنفس سطور ``GLEntry`` التي يقرأها ميزان المراجعة، ولذلك يجب أن يتطابق
الاثنان بالقرش (اختبار القبول في خطة بوصلة §٢٫٧).

قواعد البناء الخمس (الخطة §٢٫٧):
1. الفترة من تاريخ إلى تاريخ، لا شهر ميلادي.
2. الميزانية تراكمية من بداية النشاط حتى التاريخ المطلوب — لا من بداية الشهر.
3. الحسابات الأب لا تُجمَع مرتين: الرقم من الحسابات الورقية، والأب مجموع أبنائه.
4. ربح الفترة لا يُضاف إلى حقوق الملكية تلقائيًا في الدفتر؛ يظهر في الميزانية
   كسطر مشتق ومُعلَّم صراحةً («غير مُقفل»)، لا كقيد لم يُرحَّل.
5. الميزانية تُخرج متوازنة دائمًا؛ أي فرق يظهر كتحذير، لا كرقم مخفي.
"""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from apps.accounts.models import Account
from apps.ledger.models import CostCenter, GLEntry
from apps.ledger.services import cost_center_ids

MONEY = Decimal("0.0001")
ZERO = Decimal("0")

# شجرة الحسابات المصرية المزروعة: 5101 «تكلفة المبيعات» وفروعها هي تكلفة البضاعة المباعة.
# تُقرأ من الكود لأن الشجرة لا تحمل حقل تصنيف خاصًا بها بعد؛ تُغيَّر من هنا وحدها.
COGS_CODE_PREFIXES = ("5101",)

DEBIT_NATURE = {"asset", "expense"}          # مدين يزيد
CREDIT_NATURE = {"liability", "equity", "income"}  # دائن يزيد

SECTION_LABELS = {
    "asset": "الأصول",
    "liability": "الالتزامات",
    "equity": "حقوق الملكية",
}


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(MONEY, rounding=ROUND_HALF_UP)


def is_cogs(account: Account) -> bool:
    """هل الحساب داخل تكلفة البضاعة المباعة؟ (مصروف بادئته ٥١)"""
    return account.root_type == "expense" and (account.code or "").startswith(COGS_CODE_PREFIXES)


def fiscal_year_start(company, on_date: date) -> date:
    """أول يوم في السنة المالية التي تقع فيها `on_date` حسب إعداد المنشأة."""
    start_month = int(getattr(company, "fiscal_year_start_month", 1) or 1)
    year = on_date.year if on_date.month >= start_month else on_date.year - 1
    return date(year, start_month, 1)


def _balances(company, date_from=None, date_to=None, cost_center=None):
    """{account_id: (debit, credit)} للسطور داخل الفترة المطلوبة، وبمركز تكلفة إن حُدِّد."""
    entries = GLEntry.objects.filter(company=company)
    if cost_center is not None:
        entries = entries.filter(cost_center_id__in=cost_center_ids(cost_center))
    if date_from:
        entries = entries.filter(posting_date__gte=date_from)
    if date_to:
        entries = entries.filter(posting_date__lte=date_to)
    return {
        row["account_id"]: (_q(row["debit"]), _q(row["credit"]))
        for row in entries.values("account_id").annotate(debit=Sum("debit"), credit=Sum("credit"))
    }


def _signed(account: Account, balances) -> Decimal:
    """رصيد الحساب بعلامته الطبيعية: موجب يعني رصيدًا في طبيعته."""
    debit, credit = balances.get(account.id, (ZERO, ZERO))
    if account.root_type in DEBIT_NATURE:
        return _q(debit - credit)
    return _q(credit - debit)


def _section(accounts, balances):
    """صفوف العرض + الإجمالي لنوع جذر واحد، دون تجميع مزدوج."""
    accounts = list(accounts)
    if not accounts:
        return {"rows": [], "total": ZERO}
    root = next((a for a in accounts if a.parent_id is None), None)
    amounts = {a.id: _signed(a, balances) for a in accounts}
    rows = []
    for account in accounts:
        if root is not None and account.id == root.id:
            continue
        if account.is_group:
            total = sum((amounts[o.id] for o in accounts if o.path.startswith(account.path)), ZERO)
            amount = _q(total)
            if amount == 0:
                continue
        else:
            amount = amounts[account.id]
            if amount == 0:
                continue
        rows.append({
            "id": account.id,
            "code": account.code,
            "name": account.name_ar,
            "level": max(account.depth - (root.depth if root else 0) - 1, 0),
            "is_group": account.is_group,
            "amount": amount,
        })
    total = _q(sum(amounts.values(), ZERO))
    return {"rows": rows, "total": total, "root": root}


def income_statement(company, date_from: date, date_to: date, cost_center=None):
    """قائمة الدخل: الإيراد، تكلفة البضاعة المباعة، المصروفات، صافي الربح."""
    balances = _balances(company, date_from=date_from, date_to=date_to, cost_center=cost_center)
    accounts = list(Account.objects.filter(company=company, deleted_at__isnull=True).order_by("code"))

    revenue = _section([a for a in accounts if a.root_type == "income"], balances)
    expenses = [a for a in accounts if a.root_type == "expense"]
    cogs = _section([a for a in expenses if is_cogs(a)], balances)
    opex = _section([a for a in expenses if not is_cogs(a)], balances)

    gross_profit = _q(revenue["total"] - cogs["total"])
    net_profit = _q(gross_profit - opex["total"])
    return {
        "date_from": date_from,
        "date_to": date_to,
        "cost_center": cost_center,
        "revenue": revenue,
        "cogs": cogs,
        "gross_profit": gross_profit,
        "gross_margin": _q(gross_profit / revenue["total"] * 100) if revenue["total"] else None,
        "opex": opex,
        "net_profit": net_profit,
        "net_margin": _q(net_profit / revenue["total"] * 100) if revenue["total"] else None,
        "expense_total": _q(cogs["total"] + opex["total"]),
        "has_movement": bool(revenue["rows"] or cogs["rows"] or opex["rows"]),
    }


def balance_sheet(company, as_of: date, cost_center=None):
    """الميزانية العمومية: الأصول، الالتزامات، حقوق الملكية، وسطر الفرق."""
    balances = _balances(company, date_to=as_of, cost_center=cost_center)
    accounts = list(Account.objects.filter(company=company, deleted_at__isnull=True).order_by("code"))

    assets = _section([a for a in accounts if a.root_type == "asset"], balances)
    liabilities = _section([a for a in accounts if a.root_type == "liability"], balances)
    equity = _section([a for a in accounts if a.root_type == "equity"], balances)

    income = _section([a for a in accounts if a.root_type == "income"], balances)
    expense = _section([a for a in accounts if a.root_type == "expense"], balances)
    profit_derived = _q(income["total"] - expense["total"])

    equity_total = _q(equity["total"] + profit_derived)
    difference = _q(assets["total"] - liabilities["total"] - equity_total)
    return {
        "as_of": as_of,
        "cost_center": cost_center,
        "fiscal_year_start": fiscal_year_start(company, as_of),
        "assets": assets,
        "liabilities": liabilities,
        "equity": equity,
        "profit_derived": profit_derived,
        "equity_total": equity_total,
        "difference": difference,
        "balanced": abs(difference) < Decimal("0.005"),
        "total_liabilities_equity": _q(liabilities["total"] + equity_total),
    }

def lines_without_cost_center(company, date_from=None, date_to=None):
    """سطور الدفتر التي بلا مركز تكلفة — تقرير المتابعة الذي تطلبه الخطة §٢٫٨.

    بعد إضافة العمود والمركز الافتراضي لا يُنتج سطر جديد بلا مركز؛ هذا التقرير
    يكشف ما سبق الهجرة فقط، حتى يقرر المالك ترحيله أو تركه.
    """
    entries = GLEntry.objects.filter(company=company, cost_center__isnull=True)
    if date_from:
        entries = entries.filter(posting_date__gte=date_from)
    if date_to:
        entries = entries.filter(posting_date__lte=date_to)
    entries = entries.select_related("account", "posting").order_by("posting_date", "id")
    rows = [
        {
            "id": entry.id,
            "posting_date": entry.posting_date,
            "voucher": f"{entry.posting.voucher_type} {entry.posting.voucher_id}",
            "account_code": entry.account.code,
            "account_name": entry.account.name_ar,
            "debit": _q(entry.debit),
            "credit": _q(entry.credit),
        }
        for entry in entries[:500]
    ]
    totals = entries.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return {
        "rows": rows,
        "count": entries.count(),
        "total_debit": _q(totals["debit"]),
        "total_credit": _q(totals["credit"]),
        "date_from": date_from,
        "date_to": date_to,
    }
