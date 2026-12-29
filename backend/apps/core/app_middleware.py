"""حماية مسارات التطبيقات المقفولة — بتحسب التطبيق الفرعي وأبوه.

بيتسجّل بعد TenantTransactionMiddleware عشان صفحة الرفض تترسم جوّه معاملة
الـtenant ونفس سياق الشركة. المسارات العامة (دخول، تسجيل، تبديل شركة، API)
مش خاضعة لأي تطبيق فمش بتتأثر.
"""
from django.shortcuts import render
from django.urls import Resolver404, resolve

from apps.core import app_catalog
from apps.core.app_access import is_enabled


class AppAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        blocked = self._blocked_node(request)
        if blocked is not None:
            return render(request, "core/app_off.html",
                          {"app": blocked[0], "parent_app": blocked[1],
                           "company": _company_for(request)}, status=403)
        return self.get_response(request)

    @staticmethod
    def _blocked_node(request):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return None
        match = getattr(request, "resolver_match", None)
        if match is None:
            # الـresolver_match بيتحدد بعد الميدلوير، فبنحل المسار هنا بنفسنا.
            try:
                match = resolve(request.path_info)
            except Resolver404:
                return None
        key = app_catalog.route_owner(match.url_name) or app_catalog.path_owner(request.path_info)
        if key is None:
            return None
        company = _company_for(request)
        if company is None:
            return None
        if is_enabled(company, key):
            return None
        found = app_catalog.node(key)
        parent_key = app_catalog.parent_key(key)
        parent = app_catalog.node(parent_key) if parent_key else None
        return found, parent


def _company_for(request):
    """الشركة الحالية من الجلسة، وإلا أول عضوية نشطة."""
    from apps.core.models import Membership

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return None
    company_id = request.session.get("company_id")
    if company_id:
        membership = Membership.objects.filter(
            user=user, company_id=company_id, is_active=True
        ).select_related("company").first()
        if membership:
            return membership.company
    membership = Membership.objects.filter(user=user, is_active=True).select_related("company").first()
    return membership.company if membership else None
