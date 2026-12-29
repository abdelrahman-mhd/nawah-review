"""قراءة وكتابة تفعيل التطبيقات لشركة — كل الشاشات بتتكلم من هنا.

الشجرة من مستويين (تطبيق رئيسي > تطبيقات فرعية)، وبتتقرأ من الكتالوج المدمج
(`app_catalog`) اللي بيضم تطبيقات الكود + تطبيقات أدمن المنصة. القواعد:
- التطبيقات الأساسية (`required`) مفعّلة دايمًا ومينفعش تتوقف.
- غياب صف CompanyApp معناه الافتراضي من الكتالوج.
- التطبيق الفرعي بيمشي مع أبوه: التفعيل الفعلي = تفعيل الفرعي **و** تفعيل
  الأب. إيقاف الأب بيخفي الفرعي من غير ما يغيّر حالته المحفوظة.
"""
from apps.core import app_catalog
from apps.core.models import CompanyApp


class AppToggleError(Exception):
    """محاولة إيقاف تطبيق أساسي، أو تفعيل فرعي وأبوه مقفول، أو مفتاح مجهول."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


def overrides(company):
    """التفعيل المخزَّن صراحةً للشركة: {node_key: bool}."""
    if company is None:
        return {}
    return {row.app_key: row.enabled for row in CompanyApp.objects.filter(company=company)}


def own_state(company, key):
    """حالة العقدة لوحدها، من غير النظر لأبوه."""
    found = app_catalog.node(key)
    if found is None:
        return False
    if found["required"]:
        return True
    if company is None:
        return found["default"]
    return overrides(company).get(key, found["default"])


def is_enabled(company, key):
    """التفعيل الفعلي: العقدة مفعّلة وأبوه (وأبوه) مفعّلين."""
    if key is None:
        return True
    if app_catalog.node(key) is None:
        return True
    if not own_state(company, key):
        return False
    for ancestor in app_catalog.ancestors(key):
        if not own_state(company, ancestor):
            return False
    return True


def enabled_keys(company):
    """مفاتيح التطبيقات الرئيسية المفعّلة، بترتيب الكتالوج."""
    if company is None:
        return []
    return [key for key in app_catalog.top_keys() if is_enabled(company, key)]


def enabled_nodes(company):
    """كل العقد المفعّلة فعليًا: تطبيقات رئيسية وفرعية."""
    if company is None:
        return []
    return [key for key in app_catalog.nodes() if is_enabled(company, key)]


def enabled_children(company, key):
    return [child for child in app_catalog.children(key) if is_enabled(company, child["key"])]


def set_enabled(company, key, enabled, actor=None):
    """يفعّل/يوقف عقدة. بيرفض إيقاف أساسي، وتفعيل فرعي وأبوه مقفول."""
    found = app_catalog.node(key)
    if found is None:
        raise AppToggleError("التطبيق غير معروف.")
    if found["required"] and not enabled:
        raise AppToggleError(f"«{found['name']}» تطبيق أساسي ومينفعش يتوقف.")
    parent = app_catalog.parent_key(key)
    if enabled and parent and not is_enabled(company, parent):
        raise AppToggleError(
            f"«{found['name']}» جوه «{app_catalog.node(parent)['name']}»، وفعّل الأب الأول."
        )
    row, _ = CompanyApp.objects.update_or_create(
        company=company, app_key=key, defaults={"enabled": bool(enabled)}
    )
    if actor is not None:
        from apps.core.services import write_audit

        write_audit(
            company_id=company.id,
            actor_id=getattr(actor, "id", None),
            action="app.enabled" if enabled else "app.disabled",
            entity_type="CompanyApp",
            entity_id=f"{company.id}:{key}",
            after={"app": key, "enabled": bool(enabled)},
        )
    return row


def seed_defaults(company, actor=None):
    """يثبّت الافتراضي صراحةً لشركة جديدة لكل عقدة، فتبقى الحالة مقروءة من البيانات."""
    for key, found in app_catalog.nodes().items():
        CompanyApp.objects.get_or_create(
            company=company, app_key=key,
            defaults={"enabled": found["required"] or found["default"]},
        )


def _visible(screens):
    """الشاشات الظاهرة، ومعاها رابط جاهز (مسار أو reverse لاسم مسار)."""
    from django.urls import NoReverseMatch, reverse

    items = []
    for screen in screens:
        if screen.get("hidden"):
            continue
        href = screen["url"]
        if not screen.get("path"):
            try:
                href = reverse(screen["url"])
            except NoReverseMatch:
                continue
        items.append({**screen, "href": href})
    return items


def nav_sections(company, user=None):
    """أقسام القائمة الجانبية: تطبيق رئيسي مفعّل، وجوّاه مجموعات الشاشات."""
    sections = []
    for key in enabled_keys(company):
        app = app_catalog.node(key)
        groups = []
        own = _visible(app["screens"])
        if own:
            groups.append({"key": key, "name": None, "items": own, "flat": False})
        for child in app_catalog.children(key):
            if not is_enabled(company, child["key"]):
                continue
            items = _visible(child["screens"])
            if not items:
                continue
            # لو الفرعي له شاشة واحدة بنفس اسمه، الاسم بيتكتب مرة واحدة بس.
            flat = len(items) == 1 and items[0]["label"] == child["name"]
            groups.append({"key": child["key"], "name": child["name"], "items": items, "flat": flat})
        if not groups:
            continue
        sections.append({
            "key": key,
            "name": app["name"],
            "icon": app["icon"],
            "groups": groups,
            "items": [item for group in groups for item in group["items"]],
        })
    return sections


def _state(company, key):
    found = app_catalog.node(key)
    own = own_state(company, key)
    return {
        "key": key,
        "name": found["name"],
        "tagline": found["tagline"],
        "desc": found["desc"],
        "icon": found["icon"],
        "required": found["required"],
        "is_default": found["default"],
        "enabled": is_enabled(company, key),
        "own_enabled": own,
        "custom": found.get("custom", False),
        "screens_count": len(_visible(found["screens"])),
        "route_count": len(found["routes"]) if "routes" in found else len(found["screens"]),
        "parent": found.get("parent"),
    }


def app_states(company):
    """حالة التطبيقات الرئيسية بترتيب الكتالوج، ومعاها حالة كل تطبيق فرعي."""
    states = []
    for key in app_catalog.top_keys():
        state = _state(company, key)
        state["children"] = [_state(company, child["key"]) for child in app_catalog.children(key)]
        state["children_enabled"] = sum(1 for child in state["children"] if child["enabled"])
        state["children_count"] = len(state["children"])
        states.append(state)
    return states


def node_state(company, key):
    return _state(company, key) if app_catalog.node(key) else None


def available_apps(company):
    """التطبيقات الرئيسية اللي مش مفعّلة — المتاح لتركيبه من إدارة التطبيقات."""
    return [_state(company, key) for key in app_catalog.top_keys() if not is_enabled(company, key)]


def installed_apps(company):
    return [_state(company, key) for key in app_catalog.top_keys() if is_enabled(company, key)]


def breadcrumb(company, key):
    """مسار العقدة: الأب ثم العقدة، لأسماء الشاشة الحالية."""
    if not key or app_catalog.node(key) is None:
        return []
    trail = [app_catalog.node(parent)["name"] for parent in app_catalog.ancestors(key)]
    trail.append(app_catalog.node(key)["name"])
    return trail


__all__ = [
    "AppToggleError", "overrides", "own_state", "enabled_keys", "enabled_nodes",
    "enabled_children", "is_enabled", "set_enabled", "seed_defaults", "nav_sections",
    "app_states", "node_state", "available_apps", "installed_apps", "breadcrumb",
]
