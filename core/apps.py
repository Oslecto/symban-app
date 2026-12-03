from django.apps import AppConfig
from django.core.checks import Tags, register


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self) -> None:
        from core.checks import error_reporting_enabled

        register(error_reporting_enabled, Tags.security, deploy=True)
