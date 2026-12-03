"""Where an agent's webhook goes, and the secret that signs it (#26)."""

import ipaddress
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

from apps.agents.domain.exceptions import (
    InvalidWebhookAuthorization,
    InvalidWebhookUrl,
    WebhookHostNotAllowed,
)

# Mirrors `Agent.webhook_url` (max_length=500).
MAX_WEBHOOK_URL_LENGTH = 500
# Mirrors `Agent.webhook_authorization` (max_length=1000).
MAX_WEBHOOK_AUTHORIZATION_LENGTH = 1000

# Marks the string as a kanban.ia webhook signing secret, so a leaked one is
# easy to recognize (and to scan for), like the MCP token's `sym_`. The
# pragma: a fixed public prefix, not a secret (detect-secrets keys on the name).
SECRET_SCHEME = "whsec_"  # pragma: allowlist secret
# Enough to tell two secrets apart in the UI, too little to sign with.
SECRET_PREFIX_LENGTH = len(SECRET_SCHEME) + 6

_DEFAULT_PORTS = {"http": 80, "https": 443}
# Names that only ever mean "this machine" or "this LAN" (RFC 6761, mDNS):
# refused before any DNS lookup.
_LOCAL_ONLY_NAMES = ("localhost",)
_LOCAL_ONLY_SUFFIXES = (".localhost", ".local")


@dataclass(frozen=True)
class WebhookTarget:
    """What to resolve before connecting: the URL's host and its port."""

    host: str
    port: int


def normalize_webhook_url(raw: str, *, allow_private_hosts: bool = False) -> str:
    """The URL kanban.ia POSTs to, or "" for no webhook.

    Plain http is allowed; the signature, not the transport, proves the
    sender. Credentials in the URL are refused: they would be shown on the
    agents page and end up in logs. The signing secret is the credential.

    The host must be public: an IP literal or a name that can only mean a
    local network is refused here (SSRF). A public-looking name can still
    resolve to a private address, so the resolved addresses are checked too,
    with pick_public_address, on save and again on every send.
    `allow_private_hosts` is the dev/test escape (WEBHOOK_ALLOW_PRIVATE_HOSTS).

    Raises InvalidWebhookUrl (WebhookHostNotAllowed for a non-public host).
    """
    url = raw.strip()
    if not url:
        return ""
    if len(url) > MAX_WEBHOOK_URL_LENGTH:
        raise InvalidWebhookUrl(f"Webhook URL must be at most {MAX_WEBHOOK_URL_LENGTH} characters.")
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        # An unclosed "[" (IPv6) or a host that NFKC-normalizes into a
        # delimiter. urlsplit's message quotes the URL; ours does not.
        raise InvalidWebhookUrl(
            "Webhook URL cannot be read; check the brackets and the host."
        ) from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InvalidWebhookUrl("Webhook URL must start with http:// or https:// and name a host.")
    if parts.username is not None or parts.password is not None:
        raise InvalidWebhookUrl(
            "Webhook URL must not carry credentials; requests are signed with the secret."
        )
    _port(parts)
    if not allow_private_hosts:
        _ensure_public_host(parts.hostname)
    return url


def webhook_target(url: str) -> WebhookTarget:
    """Host and port of a URL that normalize_webhook_url accepted."""
    parts = urlsplit(url)
    return WebhookTarget(host=parts.hostname or "", port=_port(parts))


def pick_public_address(addresses: Sequence[str], *, allow_private_hosts: bool = False) -> str:
    """The address to connect to, out of what the host resolved to.

    Every address must be public, not just the first: the caller connects to
    the one returned here, but a name with any private record is a name
    someone pointed at our network. Raises WebhookHostNotAllowed.
    """
    if not addresses:
        raise WebhookHostNotAllowed()
    if not allow_private_hosts and not all(_is_public(a) for a in addresses):
        raise WebhookHostNotAllowed()
    return addresses[0]


def _port(parts: SplitResult) -> int:
    try:
        port = parts.port
    except ValueError as exc:
        raise InvalidWebhookUrl("Webhook URL has an invalid port.") from exc
    return port or _DEFAULT_PORTS[parts.scheme]


def _ensure_public_host(host: str) -> None:
    name = host.rstrip(".")
    if name in _LOCAL_ONLY_NAMES or name.endswith(_LOCAL_ONLY_SUFFIXES):
        raise WebhookHostNotAllowed()
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return  # A name: its addresses are checked once resolved.
    if not _is_public(name):
        raise WebhookHostNotAllowed()


def _is_public(address: str) -> bool:
    """False for loopback, private, link-local, shared (CGNAT), multicast,
    reserved and unspecified addresses. An IPv4-mapped IPv6 address is judged
    by the IPv4 address it carries (::ffff:127.0.0.1 is loopback)."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def issue_webhook_secret(random_part: str) -> str:
    """Build a signing secret from `random_part` (the caller supplies the
    randomness). Stored as is: HMAC needs the raw secret to sign."""
    return SECRET_SCHEME + random_part


def secret_prefix(secret: str) -> str:
    return secret[:SECRET_PREFIX_LENGTH]


# One message for every refusal: the agents page shows it under the field,
# so it states the whole rule at once.
_AUTHORIZATION_RULE = (
    f"Use printable ASCII only, up to {MAX_WEBHOOK_AUTHORIZATION_LENGTH} characters, "
    "no line breaks."
)


def normalize_webhook_authorization(raw: str) -> str:
    """The Authorization header value sent with each delivery, exactly as
    the person pasted it (scheme included, e.g. "Bearer abc"), or "" for no
    header.

    Only printable ASCII: a line break would inject headers of its own, and
    the HTTP client refuses other control or non-ASCII characters only at
    send time, quoting the value in its error. Messages never quote it.

    Raises InvalidWebhookAuthorization.
    """
    value = raw.strip()
    if len(value) > MAX_WEBHOOK_AUTHORIZATION_LENGTH:
        raise InvalidWebhookAuthorization(_AUTHORIZATION_RULE)
    if not all(" " <= char <= "~" for char in value):
        raise InvalidWebhookAuthorization(_AUTHORIZATION_RULE)
    return value


def webhook_settings_change(
    url_before: str,
    url_after: str,
    authorization_before: str,
    authorization_after: str,
    *,
    secret_issued: bool,
) -> dict[str, bool] | None:
    """What a save of the agent's webhook settings changed, as indicators
    only (K31.5.2): whether each is set and whether it changed, never the
    URL (it may carry a credential in its query) nor the Authorization
    value. None when the save changed nothing."""
    url_changed = url_before != url_after
    authorization_changed = authorization_before != authorization_after
    if not (url_changed or authorization_changed or secret_issued):
        return None
    return {
        "has_url": bool(url_after),
        "url_changed": url_changed,
        "has_authorization": bool(authorization_after),
        "authorization_changed": authorization_changed,
        "secret_issued": secret_issued,
    }
