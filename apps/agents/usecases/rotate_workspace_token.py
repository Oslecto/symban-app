import secrets

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import NewWorkspaceToken, require_person
from apps.agents.domain.exceptions import WorkspaceTokenNotFound
from apps.agents.domain.tokens import issue_token
from apps.agents.gateways import workspace_token_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, token_id: int, actor: Actor) -> NewWorkspaceToken:
    """Replace one workspace token: revoke it and issue a new one with the
    same label, returned raw once. Its siblings keep working.

    A replay (a double-submitted form) finds the token already revoked and
    raises WorkspaceTokenNotFound, so it never mints a second replacement.
    The row lock makes two concurrent rotations of one token do the same.

    Published as `workspace_token.rotated` to the workspace webhook
    (K31.5.2), about the new token, by label and ids only.
    UI-only (ADR-001, Exceptions). Raises CredentialsNeedAPerson for an agent.
    """
    person_id = require_person(actor)
    issued = issue_token(secrets.token_urlsafe(32))
    with transaction.atomic():
        old = workspace_token_gateway.lock_token(workspace_id, token_id)
        # An OAuth connection (K107) has no token to replace: its client
        # refreshes its own (D19).
        if old is None or old.revoked_at is not None or old.token_hash is None:
            raise WorkspaceTokenNotFound()
        workspace_token_gateway.revoke_token(old.id, person_id)
        row = workspace_token_gateway.create_token(
            workspace_id, old.label, issued.prefix, issued.token_hash, person_id
        )
        publish_change.execute(
            actor,
            DispatchEvent.WORKSPACE_TOKEN_ROTATED,
            workspace_id,
            Subject(kind=SubjectKind.WORKSPACE_TOKEN, id=row.id, name=row.label),
            revision=0,
            details={"replaced_token_id": old.id},
        )
    return NewWorkspaceToken(id=row.id, raw=issued.raw)
