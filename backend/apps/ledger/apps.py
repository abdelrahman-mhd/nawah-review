from django.apps import AppConfig


class LedgerConfig(AppConfig):
    name = "apps.ledger"
    verbose_name = "الدفتر"

    def ready(self):
        from apps.ledger import signals  # noqa: F401  (توصيل إشارة المركز الافتراضي)
