"""Whether this instance can check public forms for spam (K135.2,
ADR-003): it needs both Cloudflare Turnstile keys. Read by the page, the
integration's status (views, MCP) and the use cases alike, so the decision
lives here once."""

from django.conf import settings

# Cloudflare's test secrets (always pass, always fail, already spent).
# Development uses the first; production refuses all three (prod.py):
# with them every check passes, and captcha_gateway, which only reads
# `success` for them, skips the hostname and action checks.
TEST_SECRETS = frozenset(
    {
        "1x0000000000000000000000000000000AA",  # pragma: allowlist secret
        "2x0000000000000000000000000000000AA",  # pragma: allowlist secret
        "3x0000000000000000000000000000000AA",  # pragma: allowlist secret
    }
)


def ready() -> bool:
    return bool(settings.TURNSTILE_SITE_KEY and settings.TURNSTILE_SECRET_KEY)


def site_key() -> str:
    """The public key the page's widget shows; never the secret."""
    return str(settings.TURNSTILE_SITE_KEY)
