"""OAuth for /mcp (K107): django-oauth-toolkit's settings, built from the
public base URL so every settings module derives them the same way.

Not a settings module itself (no star-import of base): base.py, dev.py and
the tests call these functions.
"""

from typing import Any

from apps.oauth.domain.discovery import MCP_SCOPE, mcp_resource

# D13: an access token lives an hour (a leaked one is worth less); the
# client refreshes it without the person noticing. A refresh token unused
# for 30 days expires, and the person approves again.
ACCESS_TOKEN_SECONDS = 3600
REFRESH_TOKEN_SECONDS = 30 * 24 * 3600


def public_base_url(configured: str, railway_domain: str) -> str:
    """The origin the app is reached at, with no trailing slash: the OAuth
    issuer and the /mcp audience (D6). `PUBLIC_BASE_URL` when set, else the
    domain Railway injects, else "" (OAuth off, oauth.I001)."""
    if configured:
        return configured.rstrip("/")
    if railway_domain:
        return f"https://{railway_domain}"
    return ""


def oauth2_provider_settings(base_url: str) -> dict[str, Any]:
    """OAUTH2_PROVIDER for a public base URL. Any: the toolkit's settings
    mix strings, numbers, lists and dicts.

    Every RFC 9700 gate is on (the toolkit flips them in 4.0): tokens stored
    only as a hash, PKCE required and S256 only, refresh tokens rotated with
    reuse detection and no grace period (D12: a grace period needs the old
    token in clear), `iss` on the authorization response.
    """
    return {
        # Issuer and endpoint URLs from the fixed base, not the request Host.
        "OIDC_ISS_ENDPOINT": base_url,
        "OAUTH2_VALIDATOR_CLASS": "apps.oauth.validators.McpOAuth2Validator",
        "ACCESS_TOKEN_GENERATOR": "apps.oauth.generators.access_token",
        "REFRESH_TOKEN_GENERATOR": "apps.oauth.generators.refresh_token",
        "SCOPES": {MCP_SCOPE: "Use this workspace's MCP tools"},
        "DEFAULT_SCOPES": [MCP_SCOPE],
        "ACCESS_TOKEN_EXPIRE_SECONDS": ACCESS_TOKEN_SECONDS,
        "REFRESH_TOKEN_EXPIRE_SECONDS": REFRESH_TOKEN_SECONDS,
        "AUTHORIZATION_CODE_EXPIRE_SECONDS": 60,
        "ROTATE_REFRESH_TOKEN": True,
        "REFRESH_TOKEN_REUSE_PROTECTION": True,
        "REFRESH_TOKEN_GRACE_PERIOD_SECONDS": 0,
        "PKCE_REQUIRED": True,
        "REQUEST_APPROVAL_PROMPT": "force",
        # http only reaches a loopback host (RFC 8252): checked on
        # registration and on every authorization request (D14,
        # apps/oauth/domain/clients.py). The toolkit's own check knows only
        # schemes, hence oauth2_provider.W008 silenced in prod.py.
        "ALLOWED_REDIRECT_URI_SCHEMES": ["https", "http"],
        "ALLOW_URI_WILDCARDS": False,
        "OAUTH2_RESPONSE_TYPES_SUPPORTED": ["code"],
        "OAUTH2_GRANT_TYPES_SUPPORTED": ["authorization_code", "refresh_token"],
        # Public clients only (PKCE instead of a secret): registration admits
        # no other kind (apps/oauth/domain/clients.py).
        "OAUTH2_TOKEN_ENDPOINT_AUTH_METHODS_SUPPORTED": ["none"],
        "OAUTH2_PROTECTED_RESOURCE_IDENTIFIER": mcp_resource(base_url) if base_url else "",
        "OAUTH2_PROTECTED_RESOURCE_NAME": "Symban",
        # Open registration, limited by admit_client_registration (D16).
        "DCR_ENABLED": True,
        "DCR_REGISTRATION_PERMISSION_CLASSES": ("oauth2_provider.dcr.AllowAllDCRPermission",),
        "COMPLIANT_BCP_RFC9700_IMPLICIT_GRANT": True,
        "COMPLIANT_BCP_RFC9700_PASSWORD_GRANT": True,
        "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
        "COMPLIANT_BCP_RFC9700_PKCE_REQUIRED": True,
        "COMPLIANT_BCP_RFC9700_ACCESS_TOKEN_TRANSPORT": True,
        "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS": True,
        "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE": True,
        "COMPLIANT_BCP_RFC9700_REFRESH_TOKEN": True,
        "COMPLIANT_BCP_RFC9700_REDIRECT_URI_SCHEME": False,
        "COMPLIANT_BCP_RFC9700_REDIRECT_URI_MATCHING": True,
    }
