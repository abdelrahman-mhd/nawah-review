"""خدمات شجرة الحسابات: إنشاء وتعديل وأرشفة حساب، وإصلاح مسارات الأبناء.

المنطق هنا مش في الشاشة: كل قاعدة (كود مكرر، أب لازم يكون مجموعة، نوع الحساب
لازم يطابق الأب، حساب عليه حركة مينفعش يتأرشف) بتتنفذ من المكان الواحد ده،
فأي شاشة تانية تستخدمه تاخد نفس الحماية.
"""
from django.db import transaction

from apps.accounts.models import Account


class AccountError(Exception):
    """خطأ في بيانات الحساب، بيتعرض للمستخدم كرسالة واضحة."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


def _clean_code(raw):
    code = (raw or "").strip()
    if not code:
        raise AccountError("كود الحساب مطلوب.")
    if not code.replace(".", "").replace("-", "").isdigit():
        raise AccountError("الكود أرقام بس (النقطة والشرطة مسموحين).")
    if len(code) > 20:
        raise AccountError("الكود أطول من ٢٠ حرف.")
    return code


def _clean_name(raw):
    name = (raw or "").strip()
    if not name:
        raise AccountError("اسم الحساب مطلوب.")
    if len(name) > 200:
        raise AccountError("الاسم أطول من ٢٠٠ حرف.")
    return name


def has_entries(account):
    from apps.ledger.models import GLEntry

    return GLEntry.objects.filter(account=account).exists()


def rebuild_descendant_paths(account):
    """بعد تغيير الكود أو الأب، مسارات الأبناء لازم تتبني من جديد."""
    for child in Account.objects.filter(company=account.company, parent=account):
        child.path = f"{account.path}{child.code}/"
        child.depth = account.depth + 1
        Account.objects.filter(pk=child.pk).update(path=child.path, depth=child.depth)
        child.depth = account.depth + 1
        rebuild_descendant_paths(child)


@transaction.atomic
def save_account(company, data, account=None):
    """ينشئ أو يعدّل حساب. بيرجّع الحساب، أو يرفع AccountError برسالة عربية."""
    code = _clean_code(data.get("code"))
    name = _clean_name(data.get("name_ar"))
    root_type = (data.get("root_type") or "").strip()
    account_type = (data.get("account_type") or "other").strip()
    is_group = bool(data.get("is_group"))
    is_frozen = bool(data.get("is_frozen"))
    currency = (data.get("currency_code") or "").strip().upper()[:3]

    if root_type not in dict(Account.ROOT_TYPES):
        raise AccountError("نوع الحساب الأساسي مطلوب (أصول/التزامات/حقوق ملكية/إيرادات/مصروفات).")
    if account_type not in dict(Account.ACCOUNT_TYPES):
        raise AccountError("نوع الحساب الفرعي غير معروف.")

    duplicate = Account.objects.filter(company=company, code=code, deleted_at__isnull=True)
    if account is not None:
        duplicate = duplicate.exclude(pk=account.pk)
    if duplicate.exists():
        raise AccountError(f"الكود {code} مستخدم في حساب تاني.")

    parent = None
    parent_id = (str(data.get("parent_id") or "")).strip()
    if parent_id:
        parent = Account.objects.filter(company=company, pk=parent_id,
                                        deleted_at__isnull=True).first()
        if parent is None:
            raise AccountError("الحساب الأب مش موجود.")
        if not parent.is_group:
            raise AccountError("الحساب الأب لازم يكون مجموعة (بيتجمع فيه أبناء).")
        if account is not None and parent.pk == account.pk:
            raise AccountError("الحساب مينفعش يبقى أب لنفسه.")
        if account is not None and parent.path.startswith(account.path):
            raise AccountError("مينفعش تحط الحساب تحت واحد من أبنائه.")
        if parent.root_type != root_type:
            raise AccountError("نوع الحساب لازم يطابق نوع الأب.")

    if account is None:
        account = Account(company=company)

    old_path = account.path
    old_code = account.code
    if account.pk and has_entries(account):
        if root_type != account.root_type:
            raise AccountError("الحساب عليه حركة، مينفعش يتغيّر نوعه الأساسي.")
        if is_group and not account.is_group:
            raise AccountError("الحساب عليه حركة، مينفعش يتحوّل لمجموعة.")

    account.code = code
    account.name_ar = name
    account.parent = parent
    account.root_type = root_type
    account.account_type = account_type
    account.is_group = is_group
    account.is_frozen = is_frozen
    account.currency_code = currency
    account.save()

    if account.pk and (old_path != account.path or old_code != account.code):
        rebuild_descendant_paths(account)
    return account


@transaction.atomic
def archive_account(account):
    """أرشفة حساب (حذف ناعم): بترفض لو عليه حركة أو ليه أبناء نشطين."""
    if has_entries(account):
        raise AccountError("الحساب عليه حركة في الدفتر، مينفعش يتأرشف. أقفل الحساب بدل الأرشفة.")
    if Account.objects.filter(company=account.company, parent=account,
                              deleted_at__isnull=True).exists():
        raise AccountError("الحساب عليه حسابات فرعية، انقلها أو أرشفها الأول.")
    from django.utils import timezone

    account.deleted_at = timezone.now()
    account.save(update_fields=["deleted_at"])
    return account
