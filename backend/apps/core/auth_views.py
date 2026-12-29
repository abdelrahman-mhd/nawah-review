"""Login view with throttling and a clear message when the door is locked."""
from django.contrib.auth.views import LoginView
from django.shortcuts import render

from apps.core.security import LoginThrottle


class ThrottledLoginView(LoginView):
    template_name = "core/login.html"
    throttle = LoginThrottle()

    def post(self, request, *args, **kwargs):
        username = (request.POST.get("username") or "").strip()
        if self.throttle.blocked(request, username):
            response = render(request, self.template_name, {
                "form": self.get_form(),
                "throttled": True,
                "message": "محاولات دخول كثيرة من هذا الجهاز. انتظر ربع ساعة ثم حاول تاني.",
            }, status=429)
            return response
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        user = form.get_user()
        self.throttle.reset(self.request, user.get_username())
        from django.conf import settings

        from apps.core.models import MFADevice

        device = None
        if getattr(settings, "MFA_ENABLED", False):
            device = MFADevice.objects.filter(user=user, confirmed_at__isnull=False).first()
        if device is not None:
            # Password is right; the session is not opened until the code lands.
            self.request.session["mfa_user_id"] = user.pk
            from django.shortcuts import redirect

            return redirect("mfa_verify")
        return super().form_valid(form)

    def form_invalid(self, form):
        self.throttle.record_failure(self.request, (self.request.POST.get("username") or "").strip())
        return super().form_invalid(form)
