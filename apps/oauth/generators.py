"""The token generators django-oauth-toolkit is configured with
(ACCESS_TOKEN_GENERATOR / REFRESH_TOKEN_GENERATOR, K107 D3).

`symo_` / `symr_` + 43 URL-safe characters (256 random bits), the size of a
`sym_` token. The prefix lets /mcp route the token without a second table
lookup and makes a leaked one recognizable. Only the toolkit's SHA-256
checksum of it is stored (COMPLIANT_BCP_RFC9700_TOKEN_STORAGE).
"""

import secrets

from oauthlib.common import Request

from apps.agents.domain.tokens import oauth_access_token, oauth_refresh_token


def access_token(request: Request) -> str:
    return oauth_access_token(secrets.token_urlsafe(32))


def refresh_token(request: Request) -> str:
    return oauth_refresh_token(secrets.token_urlsafe(32))
