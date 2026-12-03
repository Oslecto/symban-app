"""Upload link rows (K434). The token is never stored: rows are found by
its digest (domain/upload_links.token_digest)."""

from datetime import datetime
from uuid import UUID

from apps.agents.domain.credentials import AuthContext, CredentialKind
from apps.tasks.models import UploadLink


def create(
    link_id: UUID,
    *,
    token_digest: str,
    task_id: int,
    agent_id: int,
    auth: AuthContext,
    expires_at: datetime,
) -> UploadLink:
    """Insert the link, with the credential that asked for it."""
    return UploadLink.objects.create(
        id=link_id,
        token_digest=token_digest,
        workspace_id=auth.workspace_id,
        task_id=task_id,
        agent_id=agent_id,
        credential_kind=auth.credential_kind.value,
        credential_id=auth.credential_id,
        credential_person_id=auth.person_id,
        credential_agent_id=auth.agent_id,
        expires_at=expires_at,
    )


def get(link_id: UUID) -> UploadLink:
    """The link a replayed create_upload_link answers with."""
    return UploadLink.objects.get(pk=link_id)


def find(token_digest: str) -> UploadLink | None:
    return UploadLink.objects.filter(token_digest=token_digest).first()


def spend(token_digest: str, now: datetime) -> UploadLink | None:
    """Compare-and-set: mark the link used, only if it is unused and not
    expired at `now`, and return it; None when there is no such link. A
    concurrent upload to the same link waits on the row until this
    transaction ends, then finds it used (Postgres re-checks the condition
    on the locked row)."""
    spent = UploadLink.objects.filter(
        token_digest=token_digest, used_at__isnull=True, expires_at__gt=now
    ).update(used_at=now)
    return find(token_digest) if spent else None


def set_attachment(link_id: UUID, attachment_id: UUID) -> None:
    UploadLink.objects.filter(pk=link_id).update(attachment_id=attachment_id)


def credential(link: UploadLink) -> AuthContext:
    """The credential the link was issued to, as the MCP call had it."""
    return AuthContext(
        workspace_id=link.workspace_id,
        credential_kind=CredentialKind(link.credential_kind),
        credential_id=link.credential_id,
        agent_id=link.credential_agent_id,
        person_id=link.credential_person_id,
    )
