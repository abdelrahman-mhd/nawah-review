"""ترقيم صفحات موحّد لقوائم القراءة (بدون أي تأثير على المحركات)."""
from django.core.paginator import Paginator

PER_PAGE = 25


def paginate(request, queryset, per_page=PER_PAGE):
    """يرجع (page, qs_no_page) — qs_no_page للينكات مع الحفاظ على الفلاتر."""
    page = Paginator(queryset, per_page).get_page(request.GET.get("page") or 1)
    params = request.GET.copy()
    params.pop("page", None)
    return page, params.urlencode()
