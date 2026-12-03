from datetime import datetime

from django.utils import timezone

from apps.agents.models import AgentToken


def create_token(agent_id: int, prefix: str, token_hash: str) -> AgentToken:
    return AgentToken.objects.create(agent_id=agent_id, prefix=prefix, token_hash=token_hash)


def revoke_active_token(agent_id: int) -> None:
    """Revoke the agent's working token, if any. Already revoked rows keep
    their original revocation time.
    """
    AgentToken.objects.filter(agent_id=agent_id, revoked_at__isnull=True).update(
        revoked_at=timezone.now()
    )


def find_active_token(token_hash: str) -> AgentToken | None:
    """The working token with that hash, its agent loaded (for the workspace)."""
    rows = AgentToken.objects.select_related("agent")
    return rows.filter(token_hash=token_hash, revoked_at__isnull=True).first()


def mark_used(token_id: int) -> None:
    AgentToken.objects.filter(pk=token_id).update(last_used_at=timezone.now())


def active_tokens(agent_ids: list[int]) -> dict[int, tuple[str, datetime | None]]:
    """(prefix, last_used_at) of each agent's working token, by agent id (one
    query). Agents without one are absent: there is at most one per agent
    (constraint)."""
    rows = AgentToken.objects.filter(agent_id__in=agent_ids, revoked_at__isnull=True)
    return {
        agent_id: (prefix, last_used_at)
        for agent_id, prefix, last_used_at in rows.values_list("agent_id", "prefix", "last_used_at")
    }
