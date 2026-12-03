import secrets

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import (
    NewWorkspaceToken,
    normalize_token_label,
    require_person,
)
from apps.agents.domain.tokens import issue_token
from apps.agents.gateways import workspace_token_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, label: str, actor: Actor) -> NewWorkspaceToken:
    """Issue a new workspace MCP token and return it raw, once: only its
    hash is stored. Other tokens of the workspace keep working, so each MCP
    connection can have its own.

    UI-only: no MCP tool may call this, so a bot cannot mint credentials
    (ADR-001, Exceptions). The row records who issued it; it changes no
    task, so it writes no timeline entry (off-task audit is #100). It is
    published as `workspace_token.issued` to the workspace webhook
    (K31.5.2), by its label, never its value or prefix.

    Raises InvalidTokenLabel, and CredentialsNeedAPerson for an agent.
    """
    person_id = require_person(actor)
    clean_label = normalize_token_label(label)
    issued = issue_token(secrets.token_urlsafe(32))
    with transaction.atomic():
        row = workspace_token_gateway.create_token(
            workspace_id, clean_label, issued.prefix, issued.token_hash, person_id
        )
        publish_change.execute(
            actor,
            DispatchEvent.WORKSPACE_TOKEN_ISSUED,
            workspace_id,
            Subject(kind=SubjectKind.WORKSPACE_TOKEN, id=row.id, name=row.label),
            revision=0,
            details={},
        )
    return NewWorkspaceToken(id=row.id, raw=issued.raw)
