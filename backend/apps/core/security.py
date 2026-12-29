"""Security hardening: response headers and login throttling (V3.2 §6).

Provenance: original code. الواجهة تحتوي سكربتات داخلية (شاشة الدخول، النماذج،
مفتاح الوضع)، فالسياستة تسمح لها بـnonce عشوائي لكل طلب بدل 'unsafe-inline'.
"""
import logging
import secrets

from django.core.cache import cache
from django.http import HttpResponse

logger = logging.getLogger("nawah.security")

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "base-uri 'self'; "
    "object-src 'none'"
)


class SecurityHeadersMiddleware:
    """Attach the headers that do not depend on the request being authenticated."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        nonce = secrets.token_urlsafe(16)
        request.csp_nonce = nonce
        response = self.get_response(request)
        if not isinstance(response, HttpResponse):
            return response
        policy = CONTENT_SECURITY_POLICY.replace(
            "script-src 'self';", "script-src 'self' 'nonce-%s';" % nonce
        )
        response.setdefault("Content-Security-Policy", policy)
        response.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        return response


class LoginThrottle:
    """Fixed-window failure counter, per username+IP and per IP.

    Six failures for one account from one address in fifteen minutes, or thirty
    from one address for any accounts, stops further attempts for the window.
    """

    WINDOW_SECONDS = 900
    PER_KEY_LIMIT = 6
    PER_IP_LIMIT = 30

    @staticmethod
    def _client_ip(request) -> str:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.META.get("REMOTE_ADDR", "")

    def keys(self, request, username: str) -> tuple[str, str]:
        ip = self._client_ip(request)
        return f"login:{ip}:{(username or '').lower()}", f"login-ip:{ip}"

    def blocked(self, request, username: str) -> bool:
        key, ip_key = self.keys(request, username)
        return (cache.get(key, 0) >= self.PER_KEY_LIMIT
                or cache.get(ip_key, 0) >= self.PER_IP_LIMIT)

    def record_failure(self, request, username: str) -> None:
        for key in self.keys(request, username):
            try:
                cache.incr(key)
            except ValueError:
                cache.set(key, 1, self.WINDOW_SECONDS)
        logger.warning("login failed ip=%s user=%r", self._client_ip(request), username)

    def reset(self, request, username: str) -> None:
        key, _ = self.keys(request, username)
        cache.delete(key)
