from collections.abc import Collection
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from apps.agents.domain.entities import AgentColor
from apps.agents.domain.exceptions import AgentNameAlreadyTaken, AgentNotFound
from apps.agents.models import Agent

# The unique-name rule (Agent.Meta): its violation is a taken name; any other
# integrity error (a board of another workspace) is a bug and propagates.
_NAME_CONSTRAINT = "unique_agent_name_ci_per_board"


def create_agent(workspace_id: int, board_id: int, name: str, color: AgentColor) -> Agent:
    """Insert an agent on a board of the workspace. Translates the
    unique-name violation into the domain exception; the savepoint keeps an
    outer transaction usable afterwards.
    """
    try:
        with transaction.atomic():
            return Agent.objects.create(
                workspace_id=workspace_id, board_id=board_id, name=name, color=color
            )
    except IntegrityError as exc:
        if _NAME_CONSTRAINT not in str(exc):
            raise
        raise AgentNameAlreadyTaken() from exc


def update_agent(agent_id: int, *, name: str | None, color: AgentColor | None) -> None:
    """Set the given fields of an agent; None leaves a field as it is.
    Translates the unique-name violation as create_agent does."""
    fields: dict[str, str] = {}
    if name is not None:
        fields["name"] = name
    if color is not None:
        fields["color"] = color.value
    try:
        with transaction.atomic():
            Agent.objects.filter(pk=agent_id).update(**fields)
    except IntegrityError as exc:
        if _NAME_CONSTRAINT not in str(exc):
            raise
        raise AgentNameAlreadyTaken() from exc


def set_image(agent_id: int, image_id: UUID | None) -> None:
    """Point an agent at a stored profile image (K219), or None for none."""
    Agent.objects.filter(pk=agent_id).update(image_id=image_id)


def lock_agent(workspace_id: int, agent_id: int) -> Agent | None:
    """The agent, row-locked until the transaction ends, or None when it is
    not in that workspace. Serializes token changes for one agent.
    """
    return Agent.objects.select_for_update().filter(workspace_id=workspace_id, pk=agent_id).first()


def is_in_workspace(workspace_id: int, agent_id: int) -> bool:
    return Agent.objects.filter(workspace_id=workspace_id, pk=agent_id).exists()


def has_image(workspace_id: int, image_id: UUID) -> bool:
    """Whether an agent of the workspace, archived included, has this
    profile image (K219)."""
    return Agent.objects.filter(workspace_id=workspace_id, image_id=image_id).exists()


def is_on_board(board_id: int, agent_id: int) -> bool:
    """Archived agents included: their old tasks are still on the board."""
    return Agent.objects.filter(board_id=board_id, pk=agent_id).exists()


def find_agent(agent_id: int) -> Agent | None:
    return Agent.objects.filter(pk=agent_id).first()


def get_agent(workspace_id: int, agent_id: int) -> Agent:
    """One agent of a workspace. An agent of another workspace is reported
    exactly like a missing one."""
    try:
        return Agent.objects.get(pk=agent_id, workspace_id=workspace_id)
    except Agent.DoesNotExist as exc:
        raise AgentNotFound() from exc


def find_agent_in_workspace(workspace_id: int, agent_id: int) -> Agent | None:
    return Agent.objects.filter(workspace_id=workspace_id, pk=agent_id).first()


def list_agents(
    workspace_id: int,
    board_id: int | None = None,
    *,
    include_archived: bool = False,
    within: Collection[int] | None = None,
) -> list[Agent]:
    """Agents of one workspace, or of one of its boards, ordered by name
    (Agent.Meta.ordering), each with its board in the same query. Archived
    agents (K109) only with `include_archived`."""
    agents = Agent.objects.filter(workspace_id=workspace_id).select_related("board")
    if board_id is not None:
        agents = agents.filter(board_id=board_id)
    if not include_archived:
        agents = agents.filter(archived_at__isnull=True)
    if within is not None:
        agents = agents.filter(board_id__in=within)
    return list(agents)


def archive(agent_id: int) -> bool:
    """Archive the agent if it is active (compare and set, K109). False when
    it already was archived."""
    updated = Agent.objects.filter(pk=agent_id, archived_at__isnull=True).update(
        archived_at=timezone.now()
    )
    return updated == 1


def unarchive(agent_id: int) -> bool:
    """Restore the agent if it is archived (compare and set). False when it
    already was active."""
    updated = Agent.objects.filter(pk=agent_id, archived_at__isnull=False).update(archived_at=None)
    return updated == 1


def set_webhook_url(agent_id: int, url: str) -> None:
    Agent.objects.filter(pk=agent_id).update(webhook_url=url)


def set_webhook_secret(agent_id: int, secret: str) -> None:
    Agent.objects.filter(pk=agent_id).update(webhook_secret=secret)


def set_webhook_authorization(agent_id: int, authorization: str) -> None:
    Agent.objects.filter(pk=agent_id).update(webhook_authorization=authorization)


def bump_revision(agent_id: int) -> int:
    """Count one more published change of the agent and return the new
    revision. The UPDATE row-locks it until the transaction ends."""
    Agent.objects.filter(pk=agent_id).update(revision=F("revision") + 1)
    return Agent.objects.values_list("revision", flat=True).get(pk=agent_id)
