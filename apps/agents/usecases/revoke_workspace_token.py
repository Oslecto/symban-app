from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import require_person
from apps.agents.domain.exceptions import WorkspaceTokenNotFound
from apps.agents.gateways import workspace_token_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import Subject
from apps.dispatches.usecases import publish_change
from apps.oauth.gateways import oauth_token_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, token_id: int, actor: Actor) -> None:
    """Revoke one workspace token, or OAuth connection (K107); the others
    keep working. Safe to repeat:
    a revoked token keeps its first revocation time and who did it. The
    first revocation is published as `workspace_token.revoked` to the
    workspace webhook (K31.5.2); a repeat publishes nothing.

    UI-only (ADR-001, Exceptions). Raises WorkspaceTokenNotFound when the
    token is not this workspace's, CredentialsNeedAPerson for an agent.
    """
    person_id = require_person(actor)
    with transaction.atomic():
        token = workspace_token_gateway.lock_token(workspace_id, token_id)
        if token is None:
            raise WorkspaceTokenNotFound()
        if token.revoked_at is not None:
            return
        workspace_token_gateway.revoke_token(token_id, person_id)
        if token.oauth_application_id is not None and token.created_by_id is not None:
            # An OAuth connection (K107 D19): its client's tokens and codes
            # go too. No approver left means the toolkit already deleted
            # them with the person.
            oauth_token_gateway.delete_for(token.oauth_application_id, token.created_by_id)
        publish_change.execute(
            actor,
            DispatchEvent.WORKSPACE_TOKEN_REVOKED,
            workspace_id,
            Subject(kind=SubjectKind.WORKSPACE_TOKEN, id=token_id, name=token.label),
            revision=0,
            details={},
        )
