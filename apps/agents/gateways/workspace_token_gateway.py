from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.agents.models import WorkspaceToken


def create_token(
    workspace_id: int, label: str, prefix: str, token_hash: str, created_by_id: int
) -> WorkspaceToken:
    return WorkspaceToken.objects.create(
        workspace_id=workspace_id,
        label=label,
        prefix=prefix,
        token_hash=token_hash,
        created_by_id=created_by_id,
    )


def lock_token(workspace_id: int, token_id: int) -> WorkspaceToken | None:
    """The workspace's token row, revoked or not, locked until the end of
    the transaction so two rotations of it cannot both pass. None when it
    is not this workspace's."""
    rows = WorkspaceToken.objects.select_for_update().filter(workspace_id=workspace_id)
    return rows.filter(pk=token_id).first()


def revoke_token(token_id: int, revoked_by_id: int) -> None:
    """Revoke one token. An already revoked row keeps its first revocation."""
    WorkspaceToken.objects.filter(pk=token_id, revoked_at__isnull=True).update(
        revoked_at=timezone.now(), revoked_by_id=revoked_by_id
    )


def find_active_token(token_hash: str) -> WorkspaceToken | None:
    return WorkspaceToken.objects.filter(token_hash=token_hash, revoked_at__isnull=True).first()


def find_active_connection(application_id: int, user_id: int) -> WorkspaceToken | None:
    """The live OAuth connection (K107) a person approved for a client: what
    an access token of theirs authenticates as. At most one (unique
    constraint). A missing person is refused, never looked up: the ORM
    would turn None into IS NULL and match a connection whose approver was
    deleted (review of #192)."""
    if user_id is None:
        raise ValueError("An OAuth connection is always looked up by its person.")
    return WorkspaceToken.objects.filter(
        kind=WorkspaceToken.Kind.OAUTH,
        oauth_application_id=application_id,
        created_by_id=user_id,
        revoked_at__isnull=True,
    ).first()


def mark_used(token_id: int) -> None:
    WorkspaceToken.objects.filter(pk=token_id).update(last_used_at=timezone.now())


def list_active_tokens(workspace_id: int) -> list[WorkspaceToken]:
    """The live static tokens. OAuth connections (K107) have no prefix to
    show and their own list (K107.3)."""
    return list(
        WorkspaceToken.objects.filter(
            workspace_id=workspace_id, kind=WorkspaceToken.Kind.STATIC, revoked_at__isnull=True
        )
    )


def get_or_create_connection(
    workspace_id: int, label: str, application_id: int, created_by_id: int
) -> tuple[WorkspaceToken, bool]:
    """The person's live OAuth connection to this client (K107), created if
    there is none: (row, created). Two approvals racing hit the unique
    constraint; the loser gets the winner's row, so there is still one."""
    existing = find_active_connection(application_id, created_by_id)
    if existing is not None:
        return existing, False
    try:
        with transaction.atomic():
            row = WorkspaceToken.objects.create(
                workspace_id=workspace_id,
                kind=WorkspaceToken.Kind.OAUTH,
                label=label,
                oauth_application_id=application_id,
                created_by_id=created_by_id,
            )
    except IntegrityError:
        winner = find_active_connection(application_id, created_by_id)
        if winner is None:
            raise
        return winner, False
    return row, True


def list_active_connections(workspace_id: int) -> list[WorkspaceToken]:
    """The live OAuth connections (K107), with their client and approver."""
    rows = WorkspaceToken.objects.filter(
        workspace_id=workspace_id, kind=WorkspaceToken.Kind.OAUTH, revoked_at__isnull=True
    )
    return list(rows.select_related("oauth_application", "created_by"))


def list_in_workspace(workspace_id: int, token_ids: set[int]) -> list[WorkspaceToken]:
    """Those of the tokens and OAuth connections that belong to the
    workspace, revoked ones too, with their person (K240.2: the timeline
    names whose connection a status change came through). An id of another
    workspace is left out, so no board can name it. One query."""
    rows = WorkspaceToken.objects.filter(workspace_id=workspace_id, pk__in=token_ids)
    return list(rows.select_related("created_by"))


def label_of(token_id: int) -> str:
    """A credential's label: for an OAuth connection, its client's name."""
    return WorkspaceToken.objects.filter(pk=token_id).values_list("label", flat=True).first() or ""


def has_live_credential(workspace_id: int) -> bool:
    """Whether an AI can reach the workspace: a live access key or OAuth
    connection (K320: the setup banner's "connected")."""
    return WorkspaceToken.objects.filter(
        workspace_id=workspace_id, revoked_at__isnull=True
    ).exists()
