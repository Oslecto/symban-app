from datetime import datetime
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import require_person
from apps.agents.gateways import workspace_token_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import Subject
from apps.dispatches.usecases import publish_change
from apps.oauth.domain.clients import connection_label
from apps.oauth.domain.exceptions import NoCodeIssued, UnknownClient
from apps.oauth.gateways import oauth_client_gateway, oauth_token_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.models import WorkspaceToken


@user_action(ui_only=True)
def execute(
    workspace_id: int, client_id: str, actor: Actor, code_since: datetime
) -> "WorkspaceToken":
    """A person approves an OAuth client on the consent screen (K107 D11):
    the client's tokens will act on this workspace, as a workspace token.

    Get-or-create: one live connection per (client, person). Approving the
    same client again returns the same connection, so its events keep their
    key (D4). Only a new connection is published, as
    `workspace_token.issued` (D5).

    UI-only (ADR-001, Exceptions: workspace credentials are managed by
    people). Raises CredentialsNeedAPerson for an agent, UnknownClient when
    no client has that id, and NoCodeIssued unless the toolkit stored an
    authorization code for this client and person since `code_since` (the
    start of the approval): only a code proves the toolkit accepted the
    request, whatever the redirect URL says (re-review of #193).
    """
    person_id = require_person(actor)
    client = oauth_client_gateway.find_by_client_id(client_id)
    if client is None:
        raise UnknownClient()
    if not oauth_token_gateway.grant_stored_since(client.pk, person_id, code_since):
        raise NoCodeIssued()
    with transaction.atomic():
        connection, created = workspace_token_gateway.get_or_create_connection(
            workspace_id, connection_label(client.name), client.pk, person_id
        )
        if created:
            publish_change.execute(
                actor,
                DispatchEvent.WORKSPACE_TOKEN_ISSUED,
                workspace_id,
                Subject(kind=SubjectKind.WORKSPACE_TOKEN, id=connection.id, name=connection.label),
                revision=0,
                details={},
            )
    return connection
