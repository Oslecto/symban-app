"""Test builders for OAuth (K107): a client, a person's connection to it,
and the authorization code the approval screen would hand back."""

import base64
import hashlib
import secrets
from datetime import timedelta

import factory
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application, Grant, set_token_value

from apps.agents.domain.tokens import oauth_access_token
from apps.agents.models import WorkspaceToken

REDIRECT_URI = "https://client.example.com/callback"


class ApplicationFactory(factory.django.DjangoModelFactory[Application]):
    """A public client (no secret, PKCE), as an MCP client registers."""

    class Meta:
        model = Application

    name = factory.Sequence(lambda n: f"MCP client {n}")
    client_type = Application.CLIENT_PUBLIC
    authorization_grant_type = Application.GRANT_AUTHORIZATION_CODE
    redirect_uris = REDIRECT_URI


def oauth_connection(
    workspace_id: int, person_id: int, application: Application | None = None
) -> WorkspaceToken:
    """The row a person's approval writes (K107.2's approve_connection)."""
    application = application or ApplicationFactory.create()
    return WorkspaceToken.objects.create(
        workspace_id=workspace_id,
        kind=WorkspaceToken.Kind.OAUTH,
        label=application.name[:40],
        oauth_application=application,
        created_by_id=person_id,
    )


def pkce_pair() -> tuple[str, str]:
    """(code_verifier, its S256 code_challenge), RFC 7636."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def authorization_code(
    connection: WorkspaceToken,
    challenge: str,
    *,
    resource: list[str] | None = None,
    method: str = "S256",
) -> str:
    """An unexpired code for the connection's client and person, as the
    authorization endpoint stores it after Approve."""
    code = secrets.token_urlsafe(30)
    Grant.objects.create(
        application_id=connection.oauth_application_id,
        user_id=connection.created_by_id,
        code=code,
        expires=timezone.now() + timedelta(seconds=60),
        redirect_uri=REDIRECT_URI,
        scope="mcp",
        code_challenge=challenge,
        code_challenge_method=method,
        resource=resource or [],
    )
    return code


def access_token(
    connection: WorkspaceToken,
    *,
    resource: list[str] | None = None,
    expires_in: int = 3600,
    scope: str = "mcp",
) -> str:
    """A raw `symo_` access token of the connection's client and person, as
    the token endpoint issues it (stored only as its checksum)."""
    raw = oauth_access_token(secrets.token_urlsafe(32))
    token = AccessToken(
        application_id=connection.oauth_application_id,
        user_id=connection.created_by_id,
        expires=timezone.now() + timedelta(seconds=expires_in),
        scope=scope,
        resource=resource or [],
    )
    set_token_value(token, raw)
    token.save()
    return raw
