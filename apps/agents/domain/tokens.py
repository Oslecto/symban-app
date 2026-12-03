import hashlib
from dataclasses import dataclass

# Marks the string as a Symban agent or workspace token, so a leaked one is
# easy to recognize (and to scan for). K116.2 replaced kanban.ia's `kia_` with
# no fallback: a token of the old scheme is refused (authenticate_token).
TOKEN_SCHEME = "sym_"
# Enough of the raw token to tell two tokens apart in the UI, too little to
# guess the rest: the random part after the scheme is 43 characters.
PREFIX_LENGTH = len(TOKEN_SCHEME) + 6


@dataclass(frozen=True)
class IssuedToken:
    """A freshly generated token. `raw` is shown to the person once and never
    stored; only `prefix` and `token_hash` are persisted.
    """

    raw: str
    prefix: str
    token_hash: str


def hash_token(raw: str) -> str:
    """SHA-256 hex of the raw token.

    A plain fast hash is enough: the token is 256 bits of randomness, not a
    password a person chose, so there is nothing to brute-force.
    """
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_token(secret: str) -> IssuedToken:
    """Build a token from a random `secret` (the caller supplies randomness)."""
    raw = TOKEN_SCHEME + secret
    return IssuedToken(raw=raw, prefix=raw[:PREFIX_LENGTH], token_hash=hash_token(raw))


def mask_token(raw: str) -> str:
    """The raw token as the page shows it until the person clicks Reveal."""
    return raw[:PREFIX_LENGTH] + "•" * 12


# K107: OAuth tokens (minted by django-oauth-toolkit through apps/oauth's
# generators) carry their own schemes. /mcp routes a token by its prefix, and
# a leaked one is still recognizable. Neither starts with TOKEN_SCHEME.
OAUTH_ACCESS_SCHEME = "symo_"
OAUTH_REFRESH_SCHEME = "symr_"


def oauth_access_token(secret: str) -> str:
    return OAUTH_ACCESS_SCHEME + secret


def oauth_refresh_token(secret: str) -> str:
    return OAUTH_REFRESH_SCHEME + secret


def is_oauth_access_token(raw: str) -> bool:
    return raw.startswith(OAUTH_ACCESS_SCHEME)


def is_static_token(raw: str) -> bool:
    """An agent or workspace token: the only kind looked up by hash."""
    return raw.startswith(TOKEN_SCHEME)
