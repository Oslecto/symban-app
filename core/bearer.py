"""The MCP token a plain GET may carry (`Authorization: Bearer <token>`),
for the downloads an agent reads without a session: attachments (K85.2)
and profile images (K219)."""

from django.http import HttpRequest

BEARER_PREFIX = "Bearer "


def bearer_token(request: HttpRequest) -> str | None:
    """The token of `Authorization: Bearer <token>`, "" when the header
    names none, or None without the header."""
    header = request.headers.get("Authorization")
    if header is None:
        return None
    return header.removeprefix(BEARER_PREFIX).strip() if header.startswith(BEARER_PREFIX) else ""
