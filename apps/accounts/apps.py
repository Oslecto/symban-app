from django.apps import AppConfig
from django.core.checks import Tags, register


class AccountsConfig(AppConfig):
    """People's accounts beyond signing in (K117): resetting a forgotten
    password by email. Sign-in itself stays in core (LoginView)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    label = "accounts"

    def ready(self) -> None:
        from apps.accounts.checks import email_enabled

        register(email_enabled, Tags.security, deploy=True)
