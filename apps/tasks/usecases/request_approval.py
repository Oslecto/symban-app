from collections.abc import Sequence
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentArchived, AgentNotFound
from apps.agents.gateways import agent_gateway, event_gateway
from apps.agents.usecases import check_acting_board
from apps.boards.gateways import board_access_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.payloads import McpHint
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind, Payload
from apps.tasks.domain.approvals import (
    normalize_action_label,
    normalize_options,
    normalize_question,
)
from apps.tasks.domain.exceptions import (
    ApprovalRecipientNotAllowed,
    OnlyAgentsRequestApproval,
    TaskNotFound,
)
from apps.tasks.gateways import activity_gateway, approval_gateway, task_gateway
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._timeline import activity_entry
from apps.workspaces.domain.people import display_name
from apps.workspaces.gateways import membership_gateway

if TYPE_CHECKING:
    from apps.tasks.models import ApprovalRequest


def execute(
    actor: Actor,
    workspace_id: int,
    task_id: int,
    question: str,
    action_label: str | None,
    event_id: str,
    *,
    options: Sequence[str] | None = None,
    multiple: bool = False,
    to_person_id: int | None = None,
) -> "ApprovalRequest":
    """The calling agent stops and asks a human on a task of its workspace.

    Supersede (K1.2): the task's open request, if any, becomes `superseded`
    and the new one opens, in one transaction under the task's row lock, so
    the task never has two open requests nor none in between.

    Superseding cannot be derived from state, so the call is keyed by
    (agent, event_id), recorded before the effect in the same transaction
    (CLAUDE.md, "Idempotency"): a replay answers with the request the first
    call opened and supersedes nothing, even when a newer request exists.
    The new request is published as `approval.requested` to the workspace
    webhook (K31.5.2); a replay publishes nothing.

    `options` (K269) offer labels to choose from, the first recommended;
    `multiple` lets the answer choose more than one.

    `to_person_id` (K413) asks one person, who must be an active person of
    the workspace who opens the task's board (ApprovalRecipientNotAllowed
    otherwise); without it, anyone who opens the board is asked. Anyone
    who opens it can still answer. A replay keeps the first recipient.

    Raises OnlyAgentsRequestApproval, InvalidApprovalRequest,
    ApprovalRecipientNotAllowed,
    InvalidEventId, AgentArchived (K109), or TaskNotFound for a task
    outside the workspace.
    """
    if not actor.is_agent:
        raise OnlyAgentsRequestApproval()
    event = agent_event(actor.id, event_id)
    question = normalize_question(question)
    label = normalize_action_label(action_label)
    labels = normalize_options(options, multiple=multiple)
    with transaction.atomic():
        if not event_gateway.claim(event, "request_approval"):
            return approval_gateway.get_request(event_gateway.get_result(event)["request_id"])
        _lock_active_agent(workspace_id, actor.id)
        task = task_gateway.lock_task(workspace_id, task_id)
        if task is None:
            raise TaskNotFound()
        check_acting_board.execute(actor, task.column.board_id)
        if to_person_id is not None:
            _check_recipient(workspace_id, task.column.board_id, to_person_id)
        superseded_id = approval_gateway.supersede_open(task_id)
        request = approval_gateway.create_request(
            task_id, actor.id, question, label, labels, multiple, recipient_id=to_person_id
        )
        # One entry: the superseded request is named in it rather than
        # recorded apart, as asking again is one act.
        requested = activity_gateway.record(
            task_id,
            ActivityKind.APPROVAL_REQUESTED,
            actor,
            text=question,
            payload=_requested_payload(request, superseded_id, labels),
        )
        publish_task_event.execute(
            actor,
            DispatchEvent.APPROVAL_REQUESTED,
            task_id,
            activity=activity_entry(requested),
            hint=McpHint(tool="get_approval_request", arguments={"request_id": request.pk}),
        )
        event_gateway.save_result(event, {"request_id": request.pk})
        task_changed(task_id)
        return request


def _lock_active_agent(workspace_id: int, agent_id: int) -> None:
    """Lock the asking agent's row until the transaction ends, as
    archive_agent locks it, and refuse an archived agent (K109): a request
    never opens for an agent archived meanwhile, nor slips past the
    withdrawal. Locked before the task, the order archive_agent follows
    (agent, then the tasks it writes to), so the two cannot deadlock."""
    agent = agent_gateway.lock_agent(workspace_id, agent_id)
    if agent is None:
        raise AgentNotFound()
    if agent.archived_at is not None:
        raise AgentArchived(agent_id)


def _check_recipient(workspace_id: int, board_id: int, person_id: int) -> None:
    """K413: only someone who could answer may be asked, the same rule as
    assigning a person (K395): active in the workspace, opening the board."""
    if not (
        membership_gateway.is_active_member(workspace_id, person_id)
        and board_access_gateway.can_access(workspace_id, board_id, person_id)
    ):
        raise ApprovalRecipientNotAllowed(person_id)


def _requested_payload(
    request: "ApprovalRequest", superseded_id: int | None, options: tuple[str, ...]
) -> Payload:
    payload: Payload = {
        "request_id": request.pk,
        "action_label": request.action_label,
        "superseded_request_id": superseded_id,
    }
    # A request without options keeps the entry it had before K269.
    if options:
        payload |= {"options": list(options), "multiple": request.multiple}
    # K413: the person asked, by their name then; a request for anyone
    # keeps the entry it had before.
    if request.recipient is not None:
        person = request.recipient
        name = display_name(person.first_name, person.last_name, person.username)
        payload["to"] = {"id": person.pk, "name": name}
    return payload
