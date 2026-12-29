"""طبقة الدخول والتسجيل — بوصلة.

لا تمسّ محركات المحاسبة: كل ما هنا مصادقة وعرض.
- تسجيل بالبريد (البريد هو اسم المستخدم).
- دخول على خطوتين: التحقق من الهوية، ثم كلمة المرور أو رمز على البريد.
- الرموز تُخزَّن مُهشَّرة في الكاش، صالحة ٥ دقائق، وتُستهلك مرة واحدة.
"""
import hashlib
import json
import logging
import secrets

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.forms import UserCreationForm
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.core.models import Membership, MFADevice

log = logging.getLogger(__name__)
User = get_user_model()

CODE_TTL = 300          # ٥ دقائق
CODE_MAX_TRIES = 5
FROM_EMAIL = getattr(settings, "DEFAULT_FROM_EMAIL", "بوصلة <no-reply@bosla.app>")


# ---------------------------------------------------------------- helpers
def _body(request):
    try:
        return json.loads((request.body or b"{}").decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return {}


def _ident(request):
    data = _body(request)
    value = (data.get("identifier") or "").strip()
    if not value:
        value = (request.POST.get("identifier") or request.POST.get("username") or "").strip()
    return value[:254]


def _find_user(identifier):
    """بالبريد أولًا ثم باسم المستخدم — يخدم الحسابات القديمة كما الجديدة."""
    if not identifier:
        return None
    user = User.objects.filter(email__iexact=identifier).first()
    if user is None:
        user = User.objects.filter(username__iexact=identifier).first()
    return user


def _allow(request, scope, limit, window):
    """حدّ بسيط في الكاش: limit محاولة كل window ثانية لكل IP+scope."""
    ip = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip() \
        or request.META.get("REMOTE_ADDR", "")
    key = f"authrl:{scope}:{ip}"
    try:
        used = cache.incr(key)
    except ValueError:
        cache.set(key, 1, window)
        used = 1
    return used <= limit


def _code_key(user_id):
    return f"authcode:{user_id}"


def _tries_key(user_id):
    return f"authcode-tries:{user_id}"


def _post_login_url(request, user):
    if not Membership.objects.filter(user=user, is_active=True).exists():
        return "/company/new/"
    return "/"


# ---------------------------------------------------------------- forms
class EmailSignupForm(UserCreationForm):
    """تسجيل بالبريد: البريد هو اسم المستخدم، فلا حقل اسم مستخدم منفصل."""

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("first_name", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = False
        self.fields["email"].required = True
        if "username" in self.fields:      # ٤.٢ يبني الحقول من Meta.fields
            self.fields["username"].required = False

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if not email:
            raise ValidationError("البريد مطلوب.")
        if User.objects.filter(email__iexact=email).exists() or \
                User.objects.filter(username__iexact=email).exists():
            raise ValidationError("هذا البريد مستخدم بالفعل. جرّب تسجيل الدخول.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.username = self.cleaned_data["email"]
        user.email = self.cleaned_data["email"]
        user.first_name = (self.cleaned_data.get("first_name") or "").strip()[:150]
        if commit:
            user.save()
        return user


# ---------------------------------------------------------------- views
def register_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = EmailSignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, "تم إنشاء الحساب. الخطوة التالية: منشأتك.")
        return redirect("company_create")
    return render(request, "core/register.html", {"form": form})


@require_POST
def login_lookup(request):
    """الخطوة ١: هل نعرف هذا البريد؟ ومن صاحبه وفي أي منشأة؟"""
    if not _allow(request, "lookup", 40, 300):
        return JsonResponse({"error": "محاولات كثيرة. انتظر قليلًا."}, status=429)
    user = _find_user(_ident(request))
    if user is None or not user.is_active:
        return JsonResponse({"found": False})
    tenants = list(
        Membership.objects.filter(user=user, is_active=True)
        .select_related("company")
        .values_list("company__name_ar", flat=True)[:6]
    )
    name = (user.get_full_name() or user.first_name or "").strip()
    return JsonResponse({
        "found": True,
        "email": user.email or user.username,
        "name": name,
        "tenants": tenants,
    })


@require_POST
def login_send_code(request):
    """إرسال رمز من ٦ أرقام. الرد عام دائمًا (لا نكشف وجود البريد في هذا المسار)."""
    if not _allow(request, "code", 8, 300):
        return JsonResponse({"sent": True})
    user = _find_user(_ident(request))
    if user is not None and user.is_active:
        code = f"{secrets.randbelow(10 ** 6):06d}"
        cache.set(_code_key(user.pk), hashlib.sha256(code.encode()).hexdigest(), CODE_TTL)
        cache.set(_tries_key(user.pk), 0, CODE_TTL)
        body = (
            "رمز الدخول إلى بوصلة:\n\n"
            f"    {code}\n\n"
            "الرمز صالح ٥ دقائق ويُستخدم مرة واحدة. إن لم تطلبه، تجاهل هذه الرسالة."
        )
        try:
            send_mail("رمز الدخول إلى بوصلة", body, FROM_EMAIL, [user.email or user.username],
                      fail_silently=False)
        except Exception:  # لا نُفشل الطلب لأن البريد لم يُضبط بعد
            log.warning("تعذّر إرسال رمز الدخول للمستخدم %s", user.pk, exc_info=True)
    return JsonResponse({"sent": True})


@require_POST
def login_verify_code(request):
    data = _body(request)
    code = (data.get("code") or "").strip()
    user = _find_user(_ident(request))
    if user is None or not user.is_active:
        return JsonResponse({"error": "الرمز غير صحيح أو منتهي. اطلب رمزًا جديدًا."}, status=400)
    stored = cache.get(_code_key(user.pk))
    tries = cache.get(_tries_key(user.pk), 0) or 0
    if not stored or tries >= CODE_MAX_TRIES:
        return JsonResponse({"error": "انتهت صلاحية الرمز. اطلب رمزًا جديدًا."}, status=400)
    if hashlib.sha256(code.encode()).hexdigest() != stored:
        cache.set(_tries_key(user.pk), tries + 1, CODE_TTL)
        return JsonResponse({"error": "الرمز غير صحيح."}, status=400)
    cache.delete(_code_key(user.pk))
    cache.delete(_tries_key(user.pk))

    if getattr(settings, "MFA_ENABLED", False) and \
            MFADevice.objects.filter(user=user, confirmed_at__isnull=False).exists():
        request.session["mfa_user_id"] = user.pk
        return JsonResponse({"redirect": "/login/otp/"})

    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return JsonResponse({"redirect": _post_login_url(request, user)})
