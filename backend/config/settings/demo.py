"""إعدادات نسخة تجريبية عامة (ليست للإنتاج): تُبنى على dev وتفتح الاستضافة العامة."""
import os

from .dev import *  # noqa: F401,F403

DEBUG = False
ALLOWED_HOSTS = ["*"]
# وسيط Codespaces يعيد كتابة Origin إلى العنوان الداخلي، فنثق به صراحةً.
_default_origins = [
    "https://*.trycloudflare.com",
    "https://*.app.github.dev",
    # وسيط Codespaces يعيد كتابة Origin إلى العنوان الداخلي (http وhttps)
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "https://localhost:8000",
    "https://127.0.0.1:8000",
]
# العنوان الدقيق للنسخة يُمرَّر من start.sh (CODESPACE_NAME) — أدق من wildcard.
CSRF_TRUSTED_ORIGINS = _default_origins + [
    u.strip() for u in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if u.strip()
]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
# الوسيط في Codespaces/Ngrok يمرر المضيف في X-Forwarded-Host؛ بهذا يطابق فحص CSRF
# بين Origin وget_host() بدل الاعتماد على قائمة أصول ثابتة.
USE_X_FORWARDED_HOST = True
X_FRAME_OPTIONS = "SAMEORIGIN"
