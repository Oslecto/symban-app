"""Where the MCP endpoint and its OAuth metadata live (K107).

Every URL derives from one public base (`PUBLIC_BASE_URL`), never from the
request's Host: the issuer and the token audience must be the same string
on every host the app answers to (D6), and a client compares them literally.
An empty base means OAuth is off (oauth.I001).
"""

from urllib.parse import urlsplit

MCP_PATH = "/mcp"
# RFC 9728 section 3.1: the well-known segment goes between the host and the
# resource's path, so the document of <base>/mcp is at this path + /mcp.
PROTECTED_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"
MCP_SCOPE = "mcp"
# RFC 6749 grant names. Only the code flow: /mcp needs a person behind every
# token, and implicit/password are gone in OAuth 2.1 (RFC 9700).
ALLOWED_GRANT_TYPES = frozenset({"authorization_code", "refresh_token"})
REALM = "Symban"


def mcp_resource(base_url: str) -> str:
    """The resource identifier of /mcp (RFC 8707/9728)."""
    return base_url + MCP_PATH


def connect_address(base_url: str) -> str:
    """What a person pastes into an OAuth MCP client (Connect AI, K121; the
    home's first step, K149): the token audience, so the public base URL,
    never a request's host (K107 D6). Empty while OAuth is off (no base URL,
    oauth.I001)."""
    return mcp_resource(base_url) if base_url else ""


def resource_metadata_url(base_url: str) -> str:
    return base_url + PROTECTED_RESOURCE_METADATA_PATH + MCP_PATH


def is_mcp_resource(candidate: str, base_url: str) -> bool:
    """Whether a `resource` a client sent names /mcp: scheme and host
    compared without case (they are case-insensitive), the path exactly,
    a trailing slash ignored. Anything else is another resource (D7)."""
    return _canonical(candidate) == _canonical(mcp_resource(base_url))


def reaches_mcp(resources: list[str], base_url: str) -> bool:
    """Whether a token bound to these resources may call /mcp. None at all
    means /mcp: it is the only protected resource here (D7)."""
    return all(is_mcp_resource(resource, base_url) for resource in resources)


def bearer_challenge(base_url: str, *, invalid_token: bool = False) -> str:
    """The `WWW-Authenticate` of a 401 from /mcp (RFC 6750 + RFC 9728
    section 5.1). With OAuth on it points the client at the metadata, which
    is how a client holding only the URL finds where to sign in."""
    params = [f'realm="{REALM}"']
    if base_url:
        params += [f'resource_metadata="{resource_metadata_url(base_url)}"', f'scope="{MCP_SCOPE}"']
    if invalid_token:
        params.append('error="invalid_token"')
    return "Bearer " + ", ".join(params)


def _canonical(uri: str) -> tuple[str, str, str, str, str] | None:
    parts = urlsplit(uri)
    if not parts.scheme or not parts.netloc:
        return None
    path = parts.path.removesuffix("/")
    return (parts.scheme.lower(), parts.netloc.lower(), path, parts.query, parts.fragment)
