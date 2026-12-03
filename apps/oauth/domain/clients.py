"""OAuth clients (K107): what an anonymous registration may claim, and how
it is shown to the person who approves it."""

from contextlib import suppress
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from apps.agents.domain.credentials import MAX_TOKEN_LABEL_LENGTH, normalize_token_label
from apps.agents.domain.exceptions import InvalidTokenLabel
from apps.oauth.domain.discovery import ALLOWED_GRANT_TYPES, is_mcp_resource
from apps.oauth.domain.exceptions import InvalidClientMetadata

# RFC 8252 section 7.3/8.3: a native client listens on the loopback
# interface of the person's own machine, where plain http cannot be sniffed.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
FALLBACK_CLIENT_NAME = "OAuth client"


def is_allowed_redirect_uri(uri: str) -> bool:
    """Where a client may have the person sent back with a code (D14):
    https anywhere, http only to a loopback host. No whitespace, no fragment
    (RFC 6749 section 3.1.2), no wildcard, no credentials in the URL."""
    # Whitespace first: the toolkit stores the list space-joined and splits
    # it again, so "https://ok/cb http://evil/cb" would become two URIs.
    if any(char.isspace() for char in uri):
        return False
    parts = urlsplit(uri)
    host = parts.hostname
    if not host or parts.fragment or "*" in parts.netloc or "@" in parts.netloc:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and host in LOOPBACK_HOSTS


def redirect_host(uri: str) -> str:
    """The host (and port) a redirect sends the person to: the one thing
    on the consent screen they can check against the client they meant.
    An internationalized host is shown in punycode, so a look-alike
    ("cl\u0430ude.ai" with a Cyrillic a) shows as what it is."""
    parts = urlsplit(uri)
    host = parts.hostname or ""
    # Not a valid IDN: shown as typed; it will not resolve anyway.
    with suppress(UnicodeError):
        host = host.encode("idna").decode("ascii")
    return f"{host}:{parts.port}" if parts.port else host


def connection_label(client_name: str) -> str:
    """The connection's label, from the name the client registered with.
    Anyone can register any name, so it is cut to the label limit, and a
    blank one or one with control or invisible characters (which could fake
    another name on screen) becomes "OAuth client"."""
    try:
        label = normalize_token_label(client_name.strip()[:MAX_TOKEN_LABEL_LENGTH])
    except InvalidTokenLabel:
        return FALLBACK_CLIENT_NAME
    return label or FALLBACK_CLIENT_NAME


def with_issuer(url: str, issuer: str) -> str:
    """The redirect with the RFC 9207 `iss` parameter, replacing any there,
    so a client talking to several servers can tell which one answered."""
    parts = urlsplit(url)
    kept = [pair for pair in parse_qsl(parts.query, keep_blank_values=True) if pair[0] != "iss"]
    query = [*kept, ("iss", issuer)]
    return urlunsplit(parts._replace(query=urlencode(query)))


def check_registration(metadata: dict[str, Any]) -> None:
    """What a dynamic registration (RFC 7591) may ask for, before the toolkit
    stores it: a public client of the code flow, redirecting to https or
    loopback. Any: the client's JSON body, unvalidated.

    Raises InvalidClientMetadata with the RFC 7591 error code.
    """
    redirect_uris = metadata.get("redirect_uris")
    if not isinstance(redirect_uris, list) or not redirect_uris:
        raise InvalidClientMetadata(
            "invalid_redirect_uri", "redirect_uris must be a non-empty list."
        )
    for uri in redirect_uris:
        if not isinstance(uri, str) or not is_allowed_redirect_uri(uri):
            raise InvalidClientMetadata(
                "invalid_redirect_uri",
                "Each redirect URI must be https, or http to 127.0.0.1, [::1] or localhost.",
            )
    grant_types = metadata.get("grant_types", ["authorization_code"])
    if (
        not isinstance(grant_types, list)
        or "authorization_code" not in grant_types
        or not set(grant_types) <= ALLOWED_GRANT_TYPES
    ):
        raise InvalidClientMetadata(
            "invalid_client_metadata", "Only authorization_code (with refresh_token) is supported."
        )
    if metadata.get("response_types", ["code"]) != ["code"]:
        raise InvalidClientMetadata("invalid_client_metadata", 'Only response_types ["code"].')
    # Public clients only (review of K107.2): PKCE stands in for a secret,
    # and no client ever holds one this server would have to keep. RFC 7591
    # defaults an absent method to client_secret_basic, so it must be sent.
    if metadata.get("token_endpoint_auth_method", "client_secret_basic") != "none":
        raise InvalidClientMetadata(
            "invalid_client_metadata", 'Only public clients: token_endpoint_auth_method "none".'
        )


def authorization_request_problem(
    state: str,
    redirect_uri: str,
    resources: list[str],
    base_url: str,
    code_challenge_method: str = "S256",
) -> str | None:
    """What is wrong with an authorization request beyond what the toolkit
    checks, or None. Shown on the page, never sent to the redirect URI (an
    attacker-chosen redirect must not be followed, D14).

    - `state` is required (D15): the client's own CSRF defense.
    - The redirect URI must be https or loopback (D14), even for a client
      an admin registered by hand.
    - `resource`, when sent, can only be /mcp (D7).
    - PKCE with S256 (D12 3/5): the toolkit requires a challenge but still
      takes `plain` at this endpoint, which a code interceptor can replay.
    """
    if not state.strip():
        return "The request has no state parameter."
    if not is_allowed_redirect_uri(redirect_uri):
        return "The redirect URI must be https, or http to a loopback address."
    if not all(is_mcp_resource(resource, base_url) for resource in resources):
        return f"This server only grants access to {base_url}/mcp."
    if code_challenge_method != "S256":
        return "The request must use PKCE with code_challenge_method=S256."
    return None
