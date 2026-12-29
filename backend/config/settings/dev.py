from .base import *  # noqa

DEBUG = True
ALLOWED_HOSTS = ["*"]

# البريد في التطوير يُطبع في الطرفية بدل الإرسال (رموز الدخول تُقرأ من السجل).
EMAIL_BACKEND = os.environ.get(
    "NAWAH_EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
DEFAULT_FROM_EMAIL = os.environ.get("NAWAH_FROM_EMAIL", "بوصلة <no-reply@bosla.app>")
