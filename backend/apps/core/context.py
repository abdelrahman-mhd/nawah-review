from apps.core.models import Company, Membership
from apps.core.notifications import latest, unread_count


def company_context(request):
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {"companies": [], "current_company": None}
    memberships = Membership.objects.filter(user=request.user, is_active=True).select_related("company")
    companies = [m.company for m in memberships]
    current_id = request.session.get("company_id")
    current = next((c for c in companies if c.id == current_id), companies[0] if companies else None)
    ids = [c.id for c in companies]
    if current and (current_id != current.id or request.session.get("company_ids") != ids):
        request.session["company_id"] = current.id
        request.session["company_ids"] = ids
    request.current_company = current
    if current is None:
        return {"companies": companies, "current_company": None,
                "unread_notifications": 0, "notifications_preview": []}
    return {"companies": companies, "current_company": current,
            "unread_notifications": unread_count(current, request.user),
            "notifications_preview": latest(current, limit=5, only_unread=True)}


def apps_context(request):
    """شجرة التطبيقات للقائمة الجانبية والمسار (breadcrumb).

    الشركة بتتقرأ من نفس منطق company_context (الجلسة ثم أول عضوية)، والتفعيل
    من app_access. الغياب = الافتراضي، فالشِركات القديمة بتشتغل من غير ترحيل.
    """
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"app_nav_sections": [], "enabled_app_keys": [], "current_app_key": None,
                "current_node": None, "current_app": None, "node_trail": []}
    company = getattr(request, "current_company", None)
    if company is None:
        company = Company.objects.filter(memberships__user=user,
                                         memberships__is_active=True).first()
    if company is None:
        return {"app_nav_sections": [], "enabled_app_keys": [], "current_app_key": None,
                "current_node": None, "current_app": None, "node_trail": []}

    from apps.core import app_catalog
    from apps.core.app_access import enabled_keys, nav_sections

    match = getattr(request, "resolver_match", None)
    key = None
    if match:
        key = app_catalog.route_owner(match.url_name) or app_catalog.path_owner(request.path_info)
    found = app_catalog.node(key) if key else None
    trail = []
    if found:
        trail = [{"key": parent, "name": app_catalog.node(parent)["name"]}
                 for parent in app_catalog.ancestors(key)]
        trail.append({"key": key, "name": found["name"]})
    return {
        "app_nav_sections": nav_sections(company),
        "enabled_app_keys": enabled_keys(company),
        "current_app_key": key,
        "current_node": found,
        "current_app": (app_catalog.node(app_catalog.ancestors(key)[0])
                        if found and app_catalog.ancestors(key) else found),
        "node_trail": trail,
    }
