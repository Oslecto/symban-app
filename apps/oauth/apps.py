from django.apps import AppConfig
from django.core.checks import Tags, register


class OauthConfig(AppConfig):
    """OAuth 2.1 for /mcp (K107), on top of django-oauth-toolkit: the plug-ins
    the toolkit is configured with (validator, token generators), the gateway
    over its tables, and the endpoints it serves."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.oauth"
    label = "oauth"

    def ready(self) -> None:
        from apps.oauth.checks import oauth_enabled

        register(oauth_enabled, Tags.security, deploy=True)
