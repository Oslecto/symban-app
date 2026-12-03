from django.apps import AppConfig
from django.core.checks import Tags, register


class IntegrationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.integrations"
    label = "integrations"

    def ready(self) -> None:
        from apps.integrations.checks import email_receiving_enabled

        register(email_receiving_enabled, Tags.security, deploy=True)
