"""Roles, permission catalog and service-layer enforcement (V3.2 §6.1).

Provenance: original code. Permissions are checked in the service layer, not
only in views, and every denial is written to the audit chain.
"""
from apps.core.models import Membership

OWNER = "owner"
SYSTEM_ADMIN = "system_admin"
ACCOUNTANT = "accountant"
TREASURER = "treasurer"
SALES = "sales"
PURCHASING = "purchasing"
STOREKEEPER = "storekeeper"
HR = "hr"
PAYROLL_OFFICER = "payroll_officer"
AUDITOR = "auditor"

READ_ONLY = {
    "report.view", "report.export", "audit.view", "invoice.view", "journal.view",
    "payment.view", "account.view",
}

ROLE_PERMISSIONS = {
    OWNER: {"*"},
    SYSTEM_ADMIN: {"settings.edit", "user.invite", "report.view", "audit.view"},
    ACCOUNTANT: READ_ONLY | {
        "journal.create", "journal.post", "journal.reverse", "invoice.create",
        "invoice.post", "invoice.reverse", "payment.post", "period.close", "period.reopen", "bank.reconcile", "settings.edit",
        "payroll.post",
    },
    TREASURER: READ_ONLY | {"payment.post", "payment.create", "bank.reconcile"},
    SALES: {"invoice.view", "invoice.create", "report.view", "account.view"},
    PURCHASING: {"invoice.view", "invoice.create", "report.view", "account.view"},
    STOREKEEPER: {"report.view", "stock.move"},
    HR: {"report.view", "employee.manage"},
    PAYROLL_OFFICER: {"report.view", "payroll.prepare", "payroll.post"},
    AUDITOR: READ_ONLY,
}

ALL_PERMISSIONS = sorted({perm for perms in ROLE_PERMISSIONS.values() for perm in perms if perm != "*"})


class PermissionDenied(Exception):
    def __init__(self, permission: str, message: str):
        self.permission = permission
        self.message = message
        super().__init__(f"{permission}: {message}")


def membership_for(user, company):
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return Membership.objects.filter(user=user, company=company, is_active=True).first()


DOCUMENT_PERMISSIONS = [
    ("invoice.create", "إنشاء فاتورة"),
    ("invoice.post", "اعتماد فاتورة"),
    ("invoice.reverse", "مرتجع / إلغاء فاتورة"),
    ("journal.create", "إنشاء قيد"),
    ("journal.post", "ترحيل قيد"),
    ("journal.reverse", "عكس قيد"),
    ("payment.create", "إنشاء سند"),
    ("payment.post", "ترحيل سند"),
    ("stock.move", "حركة مخزون"),
    ("payroll.post", "ترحيل رواتب"),
    ("report.view", "عرض التقارير"),
    ("report.export", "تصدير التقارير"),
    ("settings.edit", "تعديل الإعدادات"),
    ("audit.view", "سجل التدقيق"),
]


def default_permissions(role) -> set[str]:
    """What the factory role matrix gives this role, before company overrides."""
    perms = ROLE_PERMISSIONS.get(role, set())
    if "*" in perms:
        return set(ALL_PERMISSIONS)
    return set(perms)


def permissions_for(membership) -> set[str]:
    """Built-in permissions for the role, then this company's overrides on top.

    The owner keeps the wildcard: no override can lock the owner out of his own
    company, which keeps a bad edit from stranding the account.
    """
    if membership is None:
        return set()
    cached = getattr(membership, "_permissions_cache", None)
    if cached is not None:
        return set(cached)
    perms = default_permissions(membership.role)
    if membership.role == OWNER:
        membership._permissions_cache = perms
        return set(perms)
    from apps.core.models import DocumentPermission

    overrides = DocumentPermission.objects.filter(company_id=membership.company_id, role=membership.role)
    for row in overrides:
        if row.allowed:
            perms.add(row.permission)
        else:
            perms.discard(row.permission)
    membership._permissions_cache = perms
    return set(perms)


def has_permission(user, company, permission: str) -> bool:
    return permission in permissions_for(membership_for(user, company))


def require_permission(user, company, permission: str):
    """Return the membership, or raise PermissionDenied and audit the attempt."""
    membership = membership_for(user, company)
    if membership is not None and permission in permissions_for(membership):
        return membership
    from apps.core.services import write_audit

    write_audit(
        company_id=company.id,
        actor_id=getattr(user, "id", None),
        action="permission.denied",
        entity_type="Permission",
        entity_id=permission,
        after={"role": membership.role if membership else None},
    )
    raise PermissionDenied(permission, "ليس لديك صلاحية لتنفيذ هذا الإجراء.")
