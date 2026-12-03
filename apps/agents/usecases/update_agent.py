from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.edits import agent_changes, parse_agent_edit
from apps.agents.domain.exceptions import AgentArchived, AgentNotFound, AvatarsNotConfigured
from apps.agents.gateways import agent_gateway, avatar_storage_gateway, event_gateway
from apps.agents.usecases import check_acting_board
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.events import AgentEvent
    from apps.agents.models import Agent


@dataclass(frozen=True)
class UpdatedAgent:
    """The agent after an edit and the fields the edit changed, in the
    order name, color, image; empty when it changed nothing."""

    agent: "Agent"
    changed: tuple[str, ...]


@user_action("update_agent")
def execute(
    workspace_id: int,
    agent_id: int,
    *,
    name: str | None = None,
    color: str | None = None,
    image: bytes | None = None,
    actor: Actor | None,
    event: "AgentEvent | None" = None,
) -> UpdatedAgent:
    """Edit an agent's name, color, image or several (K109, K219); a field
    left out (None) keeps its value. The board never changes.

    `image` is the uploaded file's bytes, processed by the domain
    (process_avatar) before anything is written; b"" removes the image. A
    new image gets a new id, its bytes stored before the id is set; the
    replaced one is deleted once this commits.

    Same rules and messages as create_agent: the agents page and the MCP
    `update_agent` tool both reach it (ADR-001). A person may edit any
    agent of the workspace; an agent only the agents of its own board,
    itself included (check_acting_board, K57.4).

    Mirror state: an edit to the values the agent already has changes
    nothing and publishes nothing. A change is published as `agent.updated`
    to the workspace webhook, each changed field with its old and new value,
    naming `actor`. It changes no task, so it writes no timeline entry: the
    event is the record (K109, decision 5; the off-task audit is #100).

    `event` (MCP) is claimed before the change, in the same transaction; a
    replay answers with the first call's result and changes nothing. A call
    that fails rolls the claim back, so a retry may reuse the id.

    An archived agent is not edited: restore it first (K109).

    Raises EmptyAgentEdit, InvalidAgentName, InvalidAgentColor,
    AgentNotFound (also another workspace's agent), AgentArchived,
    AgentNameAlreadyTaken, ActingAgentOnAnotherBoard, an ImageError or
    AvatarsNotConfigured (an image edit on a server without storage).
    """
    edit = parse_agent_edit(name, color, image)
    if edit.image is not None and not avatar_storage_gateway.is_configured():
        raise AvatarsNotConfigured()
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "update_agent"):
            first = event_gateway.get_result(event)
            return UpdatedAgent(
                agent=agent_gateway.get_agent(workspace_id, first["agent_id"]),
                changed=tuple(first["changed"]),
            )
        before = agent_gateway.lock_agent(workspace_id, agent_id)
        if before is None:
            raise AgentNotFound()
        check_acting_board.execute(actor, before.board_id)
        if before.archived_at is not None:
            raise AgentArchived(agent_id)
        # A new random id per upload: its URL is cached for good.
        new_image_id = uuid4() if edit.image else None
        changes = agent_changes(
            edit,
            name=before.name,
            color=before.color,
            image_id=before.image_id,
            new_image_id=new_image_id,
        )
        if changes:
            # Name first: a taken name is refused before any file is written.
            if edit.name is not None or edit.color is not None:
                agent_gateway.update_agent(agent_id, name=edit.name, color=edit.color)
            if "image" in changes and edit.image is not None:
                _replace_image(agent_id, before.image_id, new_image_id, edit.image)
            _publish(workspace_id, agent_id, edit.name or before.name, changes, actor)
        if event is not None:
            event_gateway.save_result(event, {"agent_id": agent_id, "changed": list(changes)})
        return UpdatedAgent(
            agent=agent_gateway.get_agent(workspace_id, agent_id), changed=tuple(changes)
        )


def _replace_image(agent_id: int, old_id: UUID | None, new_id: UUID | None, content: bytes) -> None:
    """Store the new image's bytes (`content`, b"" when `new_id` is None:
    a removal) before its id is set, so an id never points at nothing (a
    crash in between leaves only an unreferenced file), then delete the old
    one once this commits."""
    if new_id is not None:
        avatar_storage_gateway.save(new_id, content)
    agent_gateway.set_image(agent_id, new_id)
    if old_id is not None:
        avatar_storage_gateway.delete_on_commit(old_id)


def _publish(
    workspace_id: int,
    agent_id: int,
    name: str,
    changes: dict[str, dict[str, str]],
    actor: Actor | None,
) -> None:
    publish_change.execute(
        actor,
        DispatchEvent.AGENT_UPDATED,
        workspace_id,
        Subject(kind=SubjectKind.AGENT, id=agent_id, name=name),
        revision=agent_gateway.bump_revision(agent_id),
        details=changes,
        hint=McpHint(tool="list_agents", arguments={}),
    )
