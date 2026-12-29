"""مقارنة الموازنة: بند، موازنة، فعلي، انحراف، نسبة (الخطة §٢٫٩).

الموازنة تُقرأ من جدول ``Budget`` والفعلي من نفس سطور ``GLEntry`` التي يقرأها
ميزان المراجعة وقائمة الدخل — لا مصدر ثالث ولا رقم مخزَّن. فلتر مركز التكلفة
يشمل شجرة المركز، مثل بقية التقارير.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from apps.accounts.models import Account
from apps.ledger.models import Budget, GLEntry
from apps.ledger.services import cost_center_ids

MONEY = Decimal("0.0001")
ZERO = Decimal("0")
CREDIT_NATURE = {"liability", "equity", "income"}


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(MONEY, rounding=ROUND_HALF_UP)


def period_range(periods):
    """أول وآخر تاريخ تغطيه الفترات المختارة."""
    periods = list(periods)
    if not periods:
        return None, None
    return min(p.start_date for p in periods), max(p.end_date for p in periods)


def budget_vs_actual(company, periods, cost_center=None):
    """جدول المقارنة: صف لكل حساب له موازنة أو حركة فعلية داخل الفترات."""
    periods = list(periods)
    date_from, date_to = period_range(periods)
    center_ids = cost_center_ids(cost_center) if cost_center is not None else None

    budgets = Budget.objects.filter(company=company, period__in=periods)
    actuals = GLEntry.objects.filter(company=company)
    if date_from and date_to:
        actuals = actuals.filter(posting_date__gte=date_from, posting_date__lte=date_to)
    if center_ids is not None:
        budgets = budgets.filter(cost_center_id__in=center_ids)
        actuals = actuals.filter(cost_center_id__in=center_ids)

    budget_by_account = {
        row["account_id"]: _q(row["amount"])
        for row in budgets.values("account_id").annotate(amount=Sum("amount"))
    }
    movement = {
        row["account_id"]: (_q(row["debit"]), _q(row["credit"]))
        for row in actuals.values("account_id").annotate(debit=Sum("debit"), credit=Sum("credit"))
    }

    accounts = {
        account.id: account
        for account in Account.objects.filter(
            company=company, deleted_at__isnull=True,
            root_type__in=("income", "expense"),  # الموازنة على الإيراد والمصروف فقط
            id__in=set(budget_by_account) | set(movement),
        ).order_by("code")
    }

    rows = []
    total_budget = total_actual = ZERO
    for account_id, account in accounts.items():
        budget = budget_by_account.get(account_id, ZERO)
        debit, credit = movement.get(account_id, (ZERO, ZERO))
        actual = _q(credit - debit) if account.root_type in CREDIT_NATURE else _q(debit - credit)
        if budget == 0 and actual == 0:
            continue
        variance = _q(budget - actual)
        pct = _q(actual / budget * 100) if budget else None
        over_budget = budget > 0 and actual > budget
        overrun = _q(actual - budget) if (over_budget and account.root_type == "expense") else ZERO
        rows.append({
            "account_id": account_id,
            "code": account.code,
            "name": account.name_ar,
            "root_type": account.root_type,
            "budget": budget,
            "actual": actual,
            "variance": variance,
            "variance_pct": pct,
            "over_budget": over_budget,
            "overrun": overrun,
            **gap_fields(actual - budget, account.root_type),
            "overrun_pct": _q(overrun / budget * 100) if overrun and budget else None,
            "unbudgeted": budget == 0,
        })
        total_budget += budget
        total_actual += actual

    groups = []
    for root_type, label in (("income", "الإيراد"), ("expense", "المصروف")):
        group_rows = [row for row in rows if row["root_type"] == root_type]
        if not group_rows:
            continue
        group_budget = _q(sum((row["budget"] for row in group_rows), ZERO))
        group_actual = _q(sum((row["actual"] for row in group_rows), ZERO))
        groups.append({
            "label": label,
            "rows": group_rows,
            "budget": group_budget,
            "actual": group_actual,
            "variance": _q(group_budget - group_actual),
            **gap_fields(group_actual - group_budget, root_type),
            "pct": _q(group_actual / group_budget * 100) if group_budget else None,
        })
    expense_group = next((g for g in groups if g["label"] == "المصروف"), None)

    return {
        "rows": rows,
        "variance": variance_block(rows),
        "groups": groups,
        "expense_budget": expense_group["budget"] if expense_group else ZERO,
        "expense_actual": expense_group["actual"] if expense_group else ZERO,
        "expense_variance": expense_group["variance"] if expense_group else ZERO,
        "expense_gap": gap_fields(
            (expense_group["actual"] - expense_group["budget"]) if expense_group else ZERO),
        "expense_pct": expense_group["pct"] if expense_group else None,
        "periods": periods,
        "date_from": date_from,
        "date_to": date_to,
        "cost_center": cost_center,
        "total_budget": _q(total_budget),
        "total_actual": _q(total_actual),
        "total_variance": _q(total_budget - total_actual),
        "total_pct": _q(total_actual / total_budget * 100) if total_budget else None,
        "has_data": bool(rows),
    }


# ---------- تقرير الانحراف (مهمة ١٩): تجاوز المصروف ظاهر لا مستنتج ----------

SHARP_OVERRUN_PCT = Decimal("25")   # تجاوز حاد: ٢٥٪ أو أكثر فوق الموازنة


def _overrun(row):
    """مبلغ التجاوز ونسبته لبند مصروف تجاوز موازنته، أو (None, None)."""
    if row["root_type"] != "expense" or not row["over_budget"]:
        return None, None
    return row["overrun"], row["overrun_pct"]


def gap_fields(variance, root_type="expense"):
    """الفرق بلغة صريحة: تجاوز/وفر للمصروف، زيادة/نقص للإيراد — لا إشارة سالبة تُخمَّن.

    ``variance`` = الفعلي − الموازنة. ``gap_over`` يعني الاتجاه السيّئ (يُلَوَّن
    تحذيريًا): تجاوز مصروف أو نقص إيراد.
    """
    amount = _q(variance)
    if root_type == "income":
        if amount > 0:
            return {"gap_amount": amount, "gap_label": "زيادة", "gap_over": False}
        if amount < 0:
            return {"gap_amount": -amount, "gap_label": "نقص", "gap_over": True}
    else:
        if amount > 0:
            return {"gap_amount": amount, "gap_label": "تجاوز", "gap_over": True}
        if amount < 0:
            return {"gap_amount": -amount, "gap_label": "وفر", "gap_over": False}
    return {"gap_amount": ZERO, "gap_label": "مطابق", "gap_over": False}


def variance_block(rows):
    """كتلة تقرير الانحراف: تجاوزات المصروف مرتّبة بالأكبر، ونقص الإيراد، وبلا موازنة.

    التجاوز يُحسب بالمبلغ والنسبة معًا، والنسبة لا تظهر بلا مبلغها ومقامها.
    """
    over, shortfalls, unbudgeted, within = [], [], [], []
    for row in rows:
        amount, pct = _overrun(row)
        if amount is not None:
            over.append({
                **row,
                "overrun": amount,
                "overrun_pct": pct,
                "severity": "sharp" if pct is not None and pct >= SHARP_OVERRUN_PCT else "over",
            })
        elif row["root_type"] == "income" and row["budget"] > 0 and row["actual"] < row["budget"]:
            shortfall = _q(row["budget"] - row["actual"])
            shortfalls.append({
                **row,
                "shortfall": shortfall,
                "shortfall_pct": _q(shortfall / row["budget"] * 100),
            })
        if row["unbudgeted"] and row["actual"] != 0:
            unbudgeted.append(row)
        if row["root_type"] == "expense" and row["budget"] > 0 and not row["over_budget"]:
            within.append(row)

    over.sort(key=lambda r: (-r["overrun"], r["code"]))
    shortfalls.sort(key=lambda r: (-r["shortfall"], r["code"]))
    unbudgeted.sort(key=lambda r: (-r["actual"], r["code"]))
    within.sort(key=lambda r: r["code"])
    over_budget_total = _q(sum((r["budget"] for r in over), ZERO))
    over_total = _q(sum((r["overrun"] for r in over), ZERO))
    return {
        "over": over,
        "shortfalls": shortfalls,
        "unbudgeted": unbudgeted,
        "within": within,
        "over_count": len(over),
        "over_total": over_total,
        "over_budget_total": over_budget_total,
        "over_pct": _q(over_total / over_budget_total * 100) if over_budget_total else None,
        "sharp_count": sum(1 for row in over if row["severity"] == "sharp"),
        "shortfall_total": _q(sum((r["shortfall"] for r in shortfalls), ZERO)),
        "unbudgeted_total": _q(sum((r["actual"] for r in unbudgeted), ZERO)),
    }


def budget_progress(company, periods):
    """كل بند موازنة مع فعله في مركزه هو وفترته — لشاشة إدخال الموازنة.

    يختلف عن ``budget_vs_actual`` في أنه لا يجمع الحساب على كل المراكز: كل بند
    يقارن بفعله داخل شجرة مركزه، فتظهر الموازنة الموزّعة على الفروع بإنصاف.
    """
    periods = list(periods)
    if not periods:
        return []
    budgets = list(
        Budget.objects.filter(company=company, period__in=periods)
        .select_related("period", "cost_center", "account")
        .order_by("-period__start_date", "cost_center__name", "account__code")
    )
    if not budgets:
        return []

    index = {}
    for period in {b.period_id: b.period for b in budgets}.values():
        rows = (GLEntry.objects.filter(company=company, posting_date__gte=period.start_date,
                                       posting_date__lte=period.end_date)
                .values("account_id", "cost_center_id")
                .annotate(debit=Sum("debit"), credit=Sum("credit")))
        by_account = {}
        for row in rows:
            by_account.setdefault(row["account_id"], {})[row["cost_center_id"]] = (
                _q(row["debit"]), _q(row["credit"]))
        index[period.id] = by_account

    scope_cache = {}
    result = []
    for budget in budgets:
        scope = scope_cache.get(budget.cost_center_id)
        if scope is None:
            scope = scope_cache[budget.cost_center_id] = set(cost_center_ids(budget.cost_center_id))
        debit = credit = ZERO
        for center_id, (d, c) in index.get(budget.period_id, {}).get(budget.account_id, {}).items():
            if center_id in scope:
                debit += d
                credit += c
        actual = _q(credit - debit) if budget.account.root_type in CREDIT_NATURE else _q(debit - credit)
        amount = _q(budget.amount)
        over_budget = budget.account.root_type == "expense" and actual > amount
        overrun = _q(actual - amount) if over_budget else ZERO
        overrun_pct = _q(overrun / amount * 100) if over_budget and amount else None
        result.append({
            "budget": budget,
            "period": budget.period,
            "cost_center": budget.cost_center,
            "account": budget.account,
            "amount": amount,
            "actual": actual,
            "variance": _q(amount - actual),
            **gap_fields(actual - amount, budget.account.root_type),
            "variance_pct": _q(actual / amount * 100) if amount else None,
            "over_budget": over_budget,
            "overrun": overrun,
            "overrun_pct": overrun_pct,
            "severity": ("sharp" if overrun_pct is not None and overrun_pct >= SHARP_OVERRUN_PCT
                         else ("over" if over_budget else None)),
        })
    return result
