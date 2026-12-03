from django.apps import AppConfig
from django.core.checks import Tags, register


class AnalyticsConfig(AppConfig):
    """Product analytics (K206): events sent to Amplitude from the server,
    through an outbox and the worker. Off without AMPLITUDE_API_KEY."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.analytics"
    label = "analytics"

    def ready(self) -> None:
        from apps.analytics.checks import analytics_enabled

        register(analytics_enabled, Tags.security, deploy=True)
