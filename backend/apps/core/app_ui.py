"""المشغّل، صفحة التطبيق (وأول ما تفتحه)، إدارة التطبيقات، ولوحة المنصة."""
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.core import app_catalog
from apps.core.app_access import (
    AppToggleError, app_states, available_apps, enabled_children, enabled_keys, is_enabled,
    node_state, set_enabled,
)
from apps.core.dashboard_ui import _current_company
from apps.core.permissions import membership_for, permissions_for


def screen_href(screen):
    """رابط الشاشة: مسار جاهز زي ما هو، أو اسم مسار بنعمله reverse."""
    if screen.get("path"):
        return screen["url"]
    return reverse(screen["url"])


def open_url(node_key):
    """الرابط اللي بيفتح عقدة: شاشة واحدة → الشاشة نفسها، غير كده → صفحة التطبيق."""
    found = app_catalog.node(node_key)
    if found is None:
        return reverse("app_launcher")
    visible = [screen for screen in found["screens"] if not screen.get("hidden")]
    if len(visible) == 1:
        return screen_href(visible[0])
    return reverse("app_home", args=[node_key])


def _screens(node):
    return [{"label": screen["label"], "url": screen_href(screen), "icon": screen["icon"]}
            for screen in node["screens"] if not screen.get("hidden")]


def _actions(node):
    actions = []
    for action in node["home"]["actions"]:
        url = action["url"]
        if not url.startswith("/"):
            try:
                url = reverse(url)
            except Exception:
                continue
        actions.append({"label": action["label"], "url": url, "kind": action["kind"]})
    return actions


def _children_cards(company, node):
    cards = []
    for child in app_catalog.children(node["key"]):
        if not is_enabled(company, child["key"]):
            continue
        cards.append({
            "key": child["key"],
            "name": child["name"],
            "tagline": child["tagline"],
            "desc": child["desc"],
            "icon": child["icon"],
            "url": open_url(child["key"]),
            "screens": _screens(child),
        })
    return cards


def _guard(request, company):
    membership = membership_for(request.user, company)
    if membership is None or "settings.edit" not in permissions_for(membership):
        raise PermissionDenied("إدارة التطبيقات تحتاج صلاحية تعديل الإعدادات.")


def _platform_guard(request):
    if not request.user.is_superuser:
        raise PermissionDenied("لوحة المنصة لأدمن المنصة بس.")


@login_required
def app_launcher(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")

    cards = []
    for key in enabled_keys(company):
        app = app_catalog.node(key)
        children = [
            {"key": child["key"], "name": child["name"], "tagline": child["tagline"],
             "icon": child["icon"], "url": open_url(child["key"]),
             "screens_count": len([s for s in child["screens"] if not s.get("hidden")])}
            for child in enabled_children(company, key)
        ]
        cards.append({
            "key": key,
            "name": app["name"],
            "tagline": app["tagline"],
            "desc": app["desc"],
            "icon": app["icon"],
            "url": open_url(key),
            "links": _screens(app)[1:4] if not children else [],
            "children": children,
            "children_count": len(children),
            "screens_count": len(app["screens"]),
        })
    can_manage = "settings.edit" in permissions_for(membership_for(request.user, company))
    return render(request, "core/apps_launcher.html", {
        "company": company,
        "active": "apps",
        "cards": cards,
        "can_manage": can_manage,
        "is_platform_admin": request.user.is_superuser,
        "card_count": len(cards),
    })


@login_required
def app_home(request, node_key):
    """صفحة تطبيق: أول ما تفتحه بيظهر إيه — الشاشات، الأزرار، والافتراضيات."""
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    found = app_catalog.node(node_key)
    if found is None:
        raise Http404("التطبيق غير موجود.")

    if not is_enabled(company, node_key):
        parent_key = app_catalog.parent_key(node_key)
        parent = app_catalog.node(parent_key) if parent_key else None
        return render(request, "core/app_off.html",
                      {"app": found, "parent_app": parent, "company": company}, status=403)

    is_child = app_catalog.parent_key(node_key) is not None
    parent = app_catalog.node(app_catalog.parent_key(node_key)) if is_child else None
    siblings = []
    if parent is not None:
        siblings = [
            {"key": child["key"], "name": child["name"], "icon": child["icon"],
             "url": open_url(child["key"]), "on": child["key"] == node_key}
            for child in app_catalog.children(parent["key"])
            if is_enabled(company, child["key"])
        ]

    screens = _screens(found)
    if len(screens) == 1:
        screens = []

    return render(request, "core/app_home.html", {
        "company": company,
        "active": node_key,
        "app": found,
        "is_child": is_child,
        "parent_app": parent,
        "siblings": siblings,
        "screens": screens,
        "actions": _actions(found),
        "children": _children_cards(company, found) if not is_child else [],
        "trail": [{"name": app_catalog.node(key)["name"], "url": open_url(key)}
                  for key in app_catalog.ancestors(node_key)],
        "state": node_state(company, node_key),
        "can_edit_platform": request.user.is_superuser and found.get("custom"),
    })


@login_required
@require_http_methods(["GET", "POST"])
def app_settings(request):
    company = _current_company(request)
    if company is None:
        return redirect("company_create")
    _guard(request, company)

    if request.method == "POST":
        key = (request.POST.get("app") or "").strip()
        enable = request.POST.get("action") == "enable"
        try:
            set_enabled(company, key, enable, actor=request.user)
            name = app_catalog.node(key)["name"]
            messages.success(request, f"تم {'تفعيل' if enable else 'إيقاف'} «{name}».")
        except AppToggleError as error:
            messages.error(request, error.message)
        return redirect("app_settings")

    tree = app_states(company)
    available = available_apps(company)
    return render(request, "core/app_settings.html", {
        "company": company,
        "active": "app_settings",
        "apps": tree,
        "available": available,
        "enabled_count": sum(1 for node in tree if node["enabled"]),
        "total_count": len(tree),
        "enabled_sub_count": sum(node["children_enabled"] for node in tree),
        "sub_count": sum(node["children_count"] for node in tree),
        "is_platform_admin": request.user.is_superuser,
    })


# ---------------------------------------------------------------------------
# لوحة المنصة: أدمن المنصة بيضيف تطبيقات للكتالوج من غير كود.
# ---------------------------------------------------------------------------

KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)?$")


def _parse_lines(text, separator="|"):
    """سطر لكل عنصر؛ والشاشات بتتكتب «الاسم | الرابط»."""
    rows = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if separator in line:
            label, url = [part.strip() for part in line.split(separator, 1)]
        else:
            label, url = line, line
        if url:
            rows.append({"label": label or url, "url": url})
    return rows


@login_required
@require_http_methods(["GET", "POST"])
def platform_apps(request):
    """إضافة/تعديل/شيل تطبيق في الكتالوج — لأدمن المنصة بس."""
    _platform_guard(request)

    if request.method == "POST":
        action = request.POST.get("action") or "save"
        key = (request.POST.get("key") or "").strip()
        if action == "delete":
            from apps.core.models import PlatformApp

            PlatformApp.objects.filter(key=key).delete()
            app_catalog.invalidate()
            messages.success(request, f"تم شيل «{key}» من الكتالوج.")
            return redirect("platform_apps")
        if action == "hide":
            from apps.core.models import PlatformApp

            PlatformApp.objects.filter(key=key).update(is_active=False)
            app_catalog.invalidate()
            messages.success(request, f"تم إخفاء «{key}» من الكتالوج.")
            return redirect("platform_apps")

        from apps.core.models import PlatformApp

        name = (request.POST.get("name") or "").strip()
        parent_key = (request.POST.get("parent_key") or "").strip()
        errors = []
        if not KEY_RE.match(key):
            errors.append("المفتاح لازم يكون حروف إنجليزي صغيرة وأرقام، ونقطة واحدة للفرعي.")
        if not name:
            errors.append("الاسم مطلوب.")
        if parent_key and app_catalog.node(parent_key) is None:
            errors.append("التطبيق الأب مش موجود.")
        if parent_key and app_catalog.parent_key(parent_key):
            errors.append("التطبيق الأب لازم يكون تطبيق رئيسي، مش فرعي.")
        if not errors:
            PlatformApp.objects.update_or_create(
                key=key,
                defaults={
                    "name": name,
                    "tagline": (request.POST.get("tagline") or "").strip()[:120],
                    "desc": (request.POST.get("desc") or "").strip(),
                    "icon": request.POST.get("icon") or "grid",
                    "parent_key": parent_key,
                    "default": request.POST.get("default") == "on",
                    "required": request.POST.get("required") == "on",
                    "order": int(request.POST.get("order") or 100),
                    "is_active": True,
                    "screens": _parse_lines(request.POST.get("screens")),
                    "defaults": [line.strip() for line in (request.POST.get("defaults") or "").splitlines()
                                 if line.strip()],
                },
            )
            app_catalog.invalidate()
            messages.success(request, f"تم حفظ «{name}» في الكتالوج.")
            return redirect("platform_apps")
        for error in errors:
            messages.error(request, error)

    from apps.core.models import PlatformApp

    rows = list(PlatformApp.objects.all().order_by("order", "id"))
    return render(request, "core/platform_apps.html", {
        "company": _current_company(request),
        "active": "platform_apps",
        "rows": rows,
        "builtins": [(key, app_catalog.node(key)["name"]) for key in app_catalog.top_keys()
                     if not app_catalog.node(key).get("custom")],
        "icons": app_catalog.ICON_CHOICES,
        "edit": request.POST if request.method == "POST" else {},
    })
