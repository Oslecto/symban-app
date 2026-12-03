from django.apps import AppConfig
from django.core.checks import Tags, register


class LifecycleConfig(AppConfig):
    """Activation and reactivation emails to new owners (K322), off until
    LIFECYCLE_EMAILS_ENABLED, and the onboarding events (K326.5), off until
    ONBOARDING_EVENTS_URL and ONBOARDING_EVENTS_SECRET. The rules are in
    domain/."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.lifecycle"
    label = "lifecycle"

    def ready(self) -> None:
        from apps.lifecycle.checks import onboarding_events_configured

        register(onboarding_events_configured, Tags.security, deploy=True)
