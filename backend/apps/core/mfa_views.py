"""MFA screens: enrol a TOTP device, verify at login, disable it."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core import mfa
from apps.core.models import MFADevice


@login_required
def mfa_setup(request):
    """Show the secret once, then confirm with a code before it is trusted."""
    if not getattr(settings, "MFA_ENABLED", False):
        messages.info(request, "التحقق الثنائي متوقف حاليًا؛ الدخول باسم المستخدم وكلمة المرور فقط.")
        return redirect("dashboard")
    device = MFADevice.objects.filter(user=request.user).first()
    if device and device.confirmed:
        return render(request, "core/mfa_setup.html", {"device": device, "enrolled": True})
    if device is None:
        device = MFADevice(user=request.user)
        device.set_secret(mfa.generate_secret())
        device.save()
    secret = device.secret()
    return render(request, "core/mfa_setup.html", {
        "device": device, "enrolled": False, "secret": secret,
        "uri": mfa.provisioning_uri(secret, request.user.get_username()),
    })


@login_required
@require_POST
def mfa_confirm(request):
    device = MFADevice.objects.filter(user=request.user).first()
    if not getattr(settings, "MFA_ENABLED", False):
        return redirect("dashboard")
    if device is None:
        return redirect("mfa_setup")
    step = mfa.verify(device.secret(), request.POST.get("code", ""), last_step=None)
    if step is None:
        messages.error(request, "الكود غير صحيح أو منتهي الصلاحية. جرّب الكود الحالي من التطبيق.")
        return redirect("mfa_setup")
    codes = mfa.generate_backup_codes()
    device.confirmed_at = timezone.now()
    device.last_step = step
    device.backup_codes = [mfa.hash_backup_code(code) for code in codes]
    device.save(update_fields=["confirmed_at", "last_step", "backup_codes"])
    messages.success(request, "تم تفعيل التحقق الثنائي. احفظ أكواد الاستعادة الآن.")
    return render(request, "core/mfa_backup_codes.html", {"codes": codes})


@login_required
@require_POST
def mfa_disable(request):
    MFADevice.objects.filter(user=request.user).delete()
    messages.success(request, "تم إلغاء التحقق الثنائي.")
    return redirect("mfa_setup")


def mfa_verify(request):
    """Second step after the password: a TOTP code or a backup code."""
    if not getattr(settings, "MFA_ENABLED", False):
        return redirect("login")
    user_id = request.session.get("mfa_user_id")
    if not user_id:
        return redirect("login")
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.filter(pk=user_id).first()
    device = MFADevice.objects.filter(user=user, confirmed_at__isnull=False).first() if user else None
    if device is None:
        request.session.pop("mfa_user_id", None)
        return redirect("login")

    if request.method == "POST":
        code = (request.POST.get("code") or "").strip()
        step = mfa.verify(device.secret(), code, last_step=device.last_step)
        if step is not None:
            device.last_step = step
            device.save(update_fields=["last_step"])
            request.session.pop("mfa_user_id", None)
            auth_login(request, user)
            return redirect("dashboard")
        digest = mfa.hash_backup_code(code)
        if digest in (device.backup_codes or []):
            remaining = [item for item in device.backup_codes if item != digest]
            device.backup_codes = remaining
            device.save(update_fields=["backup_codes"])
            request.session.pop("mfa_user_id", None)
            auth_login(request, user)
            messages.warning(request, f"تم الدخول بكود استعادة؛ بقي {len(remaining)} كودًا.")
            return redirect("dashboard")
        messages.error(request, "كود غير صحيح.")
    return render(request, "core/mfa_verify.html", {"username": user.get_username()})
