"""الأصول الثابتة والإهلاك الشهري (الخطة §٢٫٩، الموجة ٢).

معيار الإنجاز: «إهلاك شهر واحد يُرحَّل ويظهر في قائمة الدخل».
الإهلاك بالقسط الثابت: (التكلفة − القيمة التخريدية) ÷ عدد الشهور، وشهر واحد لكل قيد،
فلا يتكرر الإهلاك ولا يتجاوز الأصل قيمته القابلة للإهلاك.
"""
from datetime import date
from decimal import Decimal

from django.db import transaction

from apps.accounts.models import Account
from apps.ledger.models import AssetDepreciation, FixedAsset
from apps.ledger.services import GLLine, PostingError, post_voucher

QUANT = Decimal("0.0001")
ASSET_CODE = "120101"
ACCUMULATED_CODE = "120102"
DEPRECIATION_CODES = ("5109", "5108")


def _first_account(company, *, code=None, root_type=None, account_type=None):
    rows = Account.objects.filter(company=company, is_group=False, deleted_at__isnull=True)
    if code:
        rows = rows.filter(code=code)
    if root_type:
        rows = rows.filter(root_type=root_type)
    if account_type:
        rows = rows.filter(account_type=account_type)
    return rows.first()


def _defaults(company):
    asset = _first_account(company, code=ASSET_CODE)
    accumulated = _first_account(company, code=ACCUMULATED_CODE)
    depreciation = None
    for code in DEPRECIATION_CODES:
        depreciation = _first_account(company, code=code)
        if depreciation is not None:
            break
    if depreciation is None:
        depreciation = _first_account(company, root_type="expense")
    if not (asset and accumulated and depreciation):
        raise PostingError("ASSET_ACCOUNTS_MISSING",
                           "شجرة الحسابات ناقصة: أصل ثابت أو مجمع إهلاك أو مصروف إهلاك.")
    return asset, accumulated, depreciation


def _next_code(company):
    last = (FixedAsset.objects.filter(company=company).order_by("-id")
            .values_list("id", flat=True).first())
    return f"FA-{(last or 0) + 1:04d}"


def create_asset(company, *, name, cost, life_months, start_date, salvage_value=0,
                 asset_account=None, accumulated_account=None, depreciation_account=None,
                 post_purchase=True, payment_account=None, actor=None):
    name = " ".join((name or "").split())
    if not name:
        raise PostingError("ASSET_NAME_REQUIRED", "اسم الأصل مطلوب.")
    try:
        cost = Decimal(str(cost or 0))
        salvage = Decimal(str(salvage_value or 0))
    except Exception:  # noqa: BLE001
        raise PostingError("INVALID_AMOUNT", "تكلفة الأصل أو القيمة التخريدية ليست رقمًا.") from None
    if cost <= 0:
        raise PostingError("INVALID_AMOUNT", "تكلفة الأصل يجب أن تكون أكبر من صفر.")
    if salvage < 0 or salvage >= cost:
        raise PostingError("INVALID_SALVAGE",
                           "القيمة التخريدية لا تكون سالبة ولا تساوي التكلفة أو تزيد عليها.")
    try:
        life_months = int(life_months or 0)
    except (TypeError, ValueError):
        raise PostingError("INVALID_LIFE", "عدد شهور العمر الإنتاجي ليس رقمًا صحيحًا.") from None
    if life_months <= 0:
        raise PostingError("INVALID_LIFE", "عدد شهور العمر الإنتاجي يجب أن يكون أكبر من صفر.")

    default_asset, default_accumulated, default_depreciation = _defaults(company)
    with transaction.atomic():
        asset = FixedAsset.objects.create(
            company=company, code=_next_code(company), name=name[:200], cost=cost.quantize(QUANT),
            salvage_value=salvage.quantize(QUANT), life_months=life_months, start_date=start_date,
            asset_account=asset_account or default_asset,
            accumulated_account=accumulated_account or default_accumulated,
            depreciation_account=depreciation_account or default_depreciation,
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        if post_purchase:
            payer = (payment_account or _first_account(company, account_type="cash")
                     or _first_account(company, account_type="bank"))
            if payer is None:
                raise PostingError("ASSET_PAYER_MISSING",
                                   "لا يوجد حساب صندوق أو بنك لتسجيل شراء الأصل.")
            post_voucher(
                company=company, voucher_type="Asset Purchase", voucher_id=asset.code,
                posting_date=start_date,
                lines=[GLLine(account_id=asset.asset_account_id, debit=cost, remarks=asset.name),
                       GLLine(account_id=payer.id, credit=cost, remarks="شراء أصل")],
                actor=actor, allow_rounding=False, permission=None,
            )
    return asset


def monthly_amount(asset):
    base = Decimal(asset.depreciable_base or 0)
    if asset.life_months <= 0:
        return Decimal("0")
    return (base / asset.life_months).quantize(QUANT)


def period_of(value):
    if isinstance(value, date):
        return f"{value.year:04d}-{value.month:02d}"
    text = (value or "").strip()
    parts = text.split("-")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise PostingError("INVALID_PERIOD", "صيغة الشهر غير صحيحة. استخدم YYYY-MM.")
    year, month = int(parts[0]), int(parts[1])
    if not 1 <= month <= 12:
        raise PostingError("INVALID_PERIOD", "صيغة الشهر غير صحيحة. استخدم YYYY-MM.")
    return f"{year:04d}-{month:02d}"


def post_depreciation(asset, *, period, posting_date=None, actor=None, request_id=""):
    """ترحيل إهلاك شهر واحد: مصروف إهلاك مدين / مجمع إهلاك دائن."""
    period = period_of(period)
    if asset.status != "active":
        raise PostingError("ASSET_NOT_ACTIVE", f"الأصل «{asset.name}» ليس قيد الاستخدام.")
    if AssetDepreciation.objects.filter(asset=asset, period=period).exists():
        raise PostingError("DEPRECIATION_ALREADY_POSTED",
                           f"إهلاك شهر {period} مُرحَّل بالفعل للأصل «{asset.name}».")
    remaining = Decimal(asset.remaining or 0)
    if remaining <= 0:
        raise PostingError("ASSET_FULLY_DEPRECIATED",
                           f"الأصل «{asset.name}» مُهلَّك بالكامل؛ لا إهلاك جديد.")
    amount = min(monthly_amount(asset), remaining)
    if amount <= 0:
        raise PostingError("ZERO_DEPRECIATION", "قيمة الإهلاك لهذا الشهر صفر.")
    if posting_date is None:
        year, month = (int(part) for part in period.split("-"))
        posting_date = date(year, month, 1)
    with transaction.atomic():
        posting = post_voucher(
            company=asset.company, voucher_type="Depreciation", voucher_id=f"{asset.code}-{period}",
            posting_date=posting_date,
            lines=[GLLine(account_id=asset.depreciation_account_id, debit=amount,
                          remarks=f"إهلاك {period} — {asset.name}"),
                   GLLine(account_id=asset.accumulated_account_id, credit=amount,
                          remarks=f"مجمع إهلاك {period}")],
            actor=actor, request_id=request_id, allow_rounding=False, permission=None,
        )
        entry = AssetDepreciation.objects.create(asset=asset, period=period, amount=amount,
                                                posting=posting)
        asset.accumulated = (Decimal(asset.accumulated or 0) + amount).quantize(QUANT)
        if asset.remaining <= 0:
            asset.status = "fully_depreciated"
        asset.save(update_fields=["accumulated", "status"])
    return entry


def schedule(asset, *, months=12, from_period=None):
    """جدول إهلاك تقديري: الشهور القادمة والمبلغ التراكمي."""
    start = from_period or period_of(asset.start_date)
    year, month = (int(part) for part in start.split("-"))
    amount = monthly_amount(asset)
    remaining = Decimal(asset.remaining or 0)
    rows = []
    for _ in range(months):
        if remaining <= 0:
            break
        take = min(amount, remaining)
        remaining -= take
        rows.append({"period": f"{year:04d}-{month:02d}", "amount": take,
                     "remaining": remaining})
        month += 1
        if month > 12:
            month, year = 1, year + 1
    return rows
