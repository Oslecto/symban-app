from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import (
    AgentCannotArchiveItself,
    AgentManagesWorkspaceWebhook,
    AgentNotFound,
)
from apps.agents.gateways import agent_gateway, event_gateway
from apps.agents.usecases import check_acting_board
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.gateways import workspace_webhook_gateway
from apps.dispatches.usecases import publish_change
from apps.tasks.usecases import release_agent
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.domain.events import AgentEvent
    from apps.agents.models import Agent


@dataclass(frozen=True)
class ArchivedAgent:
    """The agent after an archive call; `changed` False when it already
    was archived, and then nothing was released."""

    agent: "Agent"
    changed: bool
    unassigned_task_ids: tuple[int, ...]
    withdrawn_request_ids: tuple[int, ...]


@user_action("archive_agent")
def execute(
    workspace_id: int,
    agent_id: int,
    *,
    actor: Actor,
    event: "AgentEvent | None" = None,
) -> ArchivedAgent:
    """Archive an agent (K109, approval #40, option A): it is retired, not
    deleted. It leaves the lists, cannot be assigned or act (as_agent), and
    its token stops authenticating; its history keeps its name. Restore
    with unarchive_agent.

    Archiving unassigns it from its open tasks and withdraws its open
    approval requests, each with a timeline entry naming `actor`
    (release_agent), and publishes `agent.archived` with how many of each.

    A person may archive any agent of the workspace; an agent only a peer
    of its own board (K57.4), never itself. The workspace webhook's manager
    cannot be archived: choose another manager first.

    Compare and set on `archived_at`: archiving an archived agent changes
    nothing. `event` (MCP) is claimed first, in the same transaction; a
    replay answers with the first result, and a refusal rolls the claim back.

    Raises AgentNotFound (also another workspace's agent),
    ActingAgentOnAnotherBoard, AgentCannotArchiveItself or
    AgentManagesWorkspaceWebhook.
    """
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "archive_agent"):
            return _replay(workspace_id, event)
        # The row lock serializes this with set_workspace_webhook, which
        # locks its new manager too: an archived agent never manages.
        agent = agent_gateway.lock_agent(workspace_id, agent_id)
        if agent is None:
            raise AgentNotFound()
        check_acting_board.execute(actor, agent.board_id)
        if actor.is_agent and actor.id == agent_id:
            raise AgentCannotArchiveItself()
        changed = agent.archived_at is None
        unassigned: tuple[int, ...] = ()
        withdrawn: tuple[int, ...] = ()
        if changed:
            _check_not_manager(workspace_id, agent_id)
            agent_gateway.archive(agent_id)
            released = release_agent.execute(agent_id, actor=actor)
            unassigned, withdrawn = released.unassigned_task_ids, released.withdrawn_request_ids
            _publish(workspace_id, agent, actor, unassigned, withdrawn)
        if event is not None:
            event_gateway.save_result(
                event,
                {
                    "agent_id": agent_id,
                    "changed": changed,
                    "unassigned_task_ids": list(unassigned),
                    "withdrawn_request_ids": list(withdrawn),
                },
            )
        return ArchivedAgent(
            agent=agent_gateway.get_agent(workspace_id, agent_id),
            changed=changed,
            unassigned_task_ids=unassigned,
            withdrawn_request_ids=withdrawn,
        )


def _replay(workspace_id: int, event: "AgentEvent") -> ArchivedAgent:
    first = event_gateway.get_result(event)
    return ArchivedAgent(
        agent=agent_gateway.get_agent(workspace_id, first["agent_id"]),
        changed=first["changed"],
        unassigned_task_ids=tuple(first["unassigned_task_ids"]),
        withdrawn_request_ids=tuple(first["withdrawn_request_ids"]),
    )


def _check_not_manager(workspace_id: int, agent_id: int) -> None:
    webhook = workspace_webhook_gateway.find(workspace_id)
    if webhook is not None and webhook.manager_agent_id == agent_id:
        raise AgentManagesWorkspaceWebhook()


def _publish(
    workspace_id: int,
    agent: "Agent",
    actor: Actor,
    unassigned: tuple[int, ...],
    withdrawn: tuple[int, ...],
) -> None:
    publish_change.execute(
        actor,
        DispatchEvent.AGENT_ARCHIVED,
        workspace_id,
        Subject(kind=SubjectKind.AGENT, id=agent.pk, name=agent.name),
        revision=agent_gateway.bump_revision(agent.pk),
        details={"unassigned_tasks": len(unassigned), "withdrawn_approvals": len(withdrawn)},
        hint=McpHint(tool="list_agents", arguments={"include_archived": True}),
    )
