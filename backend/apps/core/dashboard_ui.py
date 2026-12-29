"""شاشة الرئيسية — قراءة فقط. لا تلمس محركات المحاسبة ولا منطق الترحيل.

كل رقم في اللوحة يُقرأ من خدمة التقرير التفصيلي نفسها (sales_report / aging /
cash_flow) بدل حساب مستقل، فما يظهر على الكارت هو نفسه ما يظهر في تقريره.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.urls import reverse

from apps.ledger.aging import aging as aging_service
from apps.ledger.cashflow import cash_flow
from apps.ledger.models import Invoice
from apps.ledger.reports import sales_report

PAID = ["paid", "partially_returned", "posted"]
Z = Decimal("0")


def _current_company(request):
    from apps.core.models import Membership

    company_id = request.session.get("company_id")
    if company_id:
        m = Membership.objects.filter(user=request.user, company_id=company_id, is_active=True).first()
        if m:
            return m.company
    m = Membership.objects.filter(user=request.user, is_active=True).first()
    if m:
        request.session["company_id"] = m.company_id
        return m.company
    return None


def _add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


def _period(kind, today):
    if kind == "year":
        start = date(today.year, 1, 1)
        end = date(today.year + 1, 1, 1)
    elif kind == "quarter":
        q = (today.month - 1) // 3
        start = date(today.year, q * 3 + 1, 1)
        end = _add_months(start, 3)
    else:
        start = date(today.year, today.month, 1)
        end = _add_months(start, 1)
    span = (end - start).days
    return start, end, start - timedelta(days=span), start


def _net(totals):
    """Net sales as the sales report states them: gross minus returns."""
    return Decimal(totals.get("gross") or 0) - Decimal(totals.get("returned") or 0)


def _sales(company, start, end):
    """The sales report itself for [start, end) — the dashboard reads it, never recomputes it."""
    return sales_report(company, date_from=start, date_to=end - timedelta(days=1))


def _vat(company, start, end):
    out = Z
    for kind in ("sales", "purchase"):
        agg = (Invoice.objects.filter(company=company, kind=kind, status__in=PAID,
                                      posting_date__gte=start, posting_date__lt=end)
               .aggregate(v=Sum("vat_total"), r=Sum("returned_vat")))
        amount = Decimal(agg["v"] or 0) - Decimal(agg["r"] or 0)
        out += amount if kind == "sales" else -amount
    return out


def _bucket_totals(report):
    """Same buckets the aging report prints, summed across its rows."""
    totals = {label: Z for label in report["labels"]}
    for row in report["rows"]:
        for label, amount in row["buckets"].items():
            totals[label] = totals.get(label, Z) + amount
    return totals


def _series(company, months, today, end):
    """Six-month bar series straight from the sales report's monthly rows."""
    first = _add_months(date(today.year, today.month, 1), -(months - 1))
    report = sales_report(company, date_from=first, date_to=end - timedelta(days=1))
    by_month = {}
    for row in report["monthly"]:
        by_month[(row["month"].year, row["month"].month)] = (
            Decimal(row["gross"] or 0) - Decimal(row.get("returned") or 0))
    out = []
    for i in range(months - 1, -1, -1):
        start = _add_months(date(today.year, today.month, 1), -i)
        out.append({"label": f"{start.month}", "value": by_month.get((start.year, start.month), Z)})
    return out


def _top_customers(report, limit=5):
    """Top customers from the sales report's own per-customer rows."""
    rows = sorted(report["rows"], key=lambda r: Decimal(r["gross"] or 0), reverse=True)[:limit]
    return [{"name": r["customer_name"], "value": Decimal(r["gross"] or 0) - Decimal(r["returned"] or 0)}
            for r in rows]


def _fmt(v):
    v = Decimal(v or 0)
    return f"{v:,.0f}"


def _pct(now, before):
    if not before:
        return None
    return (Decimal(now) - Decimal(before)) / Decimal(before) * 100


# ---------- رسوم SVG تُبنى على الخادم ----------
def _short(v):
    return f"{float(v or 0):,.0f}"


def svg_bars(series, w=560, h=240, pad=26):
    if not series:
        return ""
    hi = max([s["value"] for s in series] + [Decimal(1)])
    bw = (w - pad * 2) / len(series)
    plot = h - pad * 2 - 22
    bars = []
    for i, s in enumerate(series):
        bh = float(s["value"]) / float(hi) * plot
        x = w - pad - bw * (i + 1) + bw * 0.2
        y = h - pad - bh
        bars.append(
            f'<g class="bar" style="--i:{i}"><rect x="{x:.1f}" y="{y:.1f}" width="{bw*0.6:.1f}" '
            f'height="{bh:.1f}" rx="5" class="bar-r"/>'
            f'<text x="{x+bw*0.3:.1f}" y="{y-7:.1f}" text-anchor="middle" class="bar-v">{_short(s["value"])}</text>'
            f'<text x="{x+bw*0.3:.1f}" y="{h-pad+16:.1f}" text-anchor="middle" class="bar-l">{s["label"]}</text></g>')
    grid = "".join(
        f'<line x1="{pad}" y1="{h-pad-gy*plot/3:.1f}" x2="{w-pad}" '
        f'y2="{h-pad-gy*plot/3:.1f}" class="grid"/>' for gy in (1, 2, 3))
    return (f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" preserveAspectRatio="none">{grid}'
            + "".join(bars) + "</svg>")


def svg_hbars(items, w=560, row=42):
    if not items:
        return ""
    hi = max([i["value"] for i in items] + [Decimal(1)])
    label_w = 178
    area = w - label_w - 10
    h = row * len(items) + 4
    out = []
    for i, it in enumerate(items):
        bw = max(float(it["value"]) / float(hi) * area, 3)
        y = i * row + 6
        out.append(
            f'<g class="hbar" style="--i:{i}">'
            f'<text x="{w-2}" y="{y+12}" text-anchor="end" class="bar-l">{it["name"][:20]}</text>'
            f'<text x="{w-2}" y="{y+26}" text-anchor="end" class="bar-v">{_short(it["value"])}</text>'
            f'<rect x="0" y="{y+4}" width="{area}" height="18" rx="5" class="track"/>'
            f'<rect x="{area-bw:.1f}" y="{y+4}" width="{bw:.1f}" height="18" rx="5" class="fill"/></g>')
    return f'<svg class="chart" viewBox="0 0 {w} {h}" role="img">' + "".join(out) + "</svg>"


def svg_donut(buckets, size=190):
    total = sum(buckets.values()) or Decimal(1)
    r, cx, cy, circ = 62, size / 2, size / 2, 2 * 3.14159 * 62
    off, parts = 0.0, []
    for i, (k, v) in enumerate(buckets.items()):
        frac = float(v) / float(total)
        dash = frac * circ
        parts.append(f'<circle class="seg s{i}" cx="{cx}" cy="{cy}" r="{r}" fill="none" '
                     f'stroke-width="18" stroke-dasharray="{dash:.1f} {circ-dash:.1f}" '
                     f'stroke-dashoffset="{-off:.1f}" transform="rotate(-90 {cx} {cy})"/>')
        off += dash
    return (f'<svg class="donut" viewBox="0 0 {size} {size}" role="img">'
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke-width="18" class="ring"/>'
            + "".join(parts) + "</svg>")


@login_required
def home(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    kind = request.GET.get("p", "month")
    if kind not in ("month", "quarter", "year"):
        kind = "month"
    today = date.today()
    start, end, prev_start, prev_end = _period(kind, today)
    last_day = end - timedelta(days=1)
    period_q = f"?from_text={start.strftime('%d/%m/%Y')}&to_text={last_day.strftime('%d/%m/%Y')}"

    sales = _sales(company, start, end)
    prev_sales = _sales(company, prev_start, prev_end)
    revenue = _net(sales["totals"])
    prev = _net(prev_sales["totals"])
    inv_total = sales["totals"]["count"]
    inv_draft = (Invoice.objects.filter(company=company, status="draft",
                                        posting_date__gte=start, posting_date__lt=end).count())

    aging_data = aging_service(company)
    receivables = aging_data["total"]
    buckets = _bucket_totals(aging_data)

    flow = cash_flow(company, date_from=start, date_to=last_day)
    cash = flow["net_change"]
    vat = _vat(company, start, end)
    series = _series(company, 6, today, end)
    top = _top_customers(sales)

    from apps.core.models import Membership

    context = {
        "company": company,
        "companies": [m.company for m in Membership.objects.filter(user=request.user, is_active=True)
                      .select_related("company")],
        "active": "home",
        "period": kind,
        "period_label": {"month": "هذا الشهر", "quarter": "هذا الربع", "year": "هذه السنة"}[kind],
        "period_start": start,
        "period_end": last_day,
        "kpi": [
            {"key": "revenue", "t": "الإيراد", "v": _fmt(revenue), "raw": f"{revenue:.2f}",
             "pct": _pct(revenue, prev), "den": f"مقابل {_fmt(prev)} في الفترة السابقة",
             "unit": company.currency_code, "url": reverse("sales_report") + period_q,
             "report": "تقرير المبيعات"},
            {"key": "invoices", "t": "فواتير الفترة", "v": f"{inv_total}", "raw": f"{inv_total}",
             "pct": None, "den": f"معتمد {inv_total} · مسودة {inv_draft}", "unit": "",
             "url": reverse("sales_report") + period_q, "report": "تقرير المبيعات"},
            {"key": "receivables", "t": "ذمم مدينة", "v": _fmt(receivables), "raw": f"{receivables:.2f}",
             "pct": None, "den": f"{sum(1 for v in buckets.values() if v)} من ٤ شرائح عليها رصيد",
             "unit": company.currency_code, "url": reverse("aging_report"), "report": "تقرير أعمار الذمم"},
            {"key": "cash", "t": "صافي النقد", "v": _fmt(cash), "raw": f"{cash:.2f}", "pct": None,
             "den": (f"تشغيلي {_fmt(flow['operating']['total'])} · استثماري "
                     f"{_fmt(flow['investing']['total'])} · تمويلي {_fmt(flow['financing']['total'])}"),
             "unit": company.currency_code, "url": reverse("cash_flow") + period_q,
             "report": "تقرير التدفق النقدي"},
        ],
        "vat": _fmt(vat),
        "series_svg": svg_bars(series),
        "top_svg": svg_hbars(top),
        "donut_svg": svg_donut(buckets),
        "buckets": [{"k": k, "v": _fmt(v), "pct": (v / receivables * 100) if receivables else 0}
                    for k, v in buckets.items()],
        "recent": (Invoice.objects.filter(company=company, posting_date__gte=start, posting_date__lt=end)
                   .select_related("party").order_by("-posting_date", "-id")[:6]),
    }
    return render(request, "core/home.html", context)
