from collections.abc import Sequence
from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.payloads import McpHint
from apps.dispatches.usecases import trigger_agents
from apps.tasks.domain.activity import ActivityKind, Payload, named
from apps.tasks.domain.approvals import (
    ApprovalState,
    keyed_options,
    normalize_answer,
    normalize_choices,
)
from apps.tasks.domain.exceptions import (
    ApprovalRequestNotFound,
    ApprovalRequestSuperseded,
    ApprovalRequestWithdrawn,
    CannotAnswerOwnRequest,
    InvalidApprovalAnswer,
)
from apps.tasks.gateways import activity_gateway, approval_gateway
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._timeline import activity_entry
from apps.tasks.usecases._waiting import recipients
from apps.workspaces.domain.entities import Person
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import ApprovalRequest


@user_action("approve", "reply")
def execute(
    actor: Actor,
    workspace_id: int,
    request_id: int,
    approve: bool,
    text: str | None,
    choices: Sequence[str] | None = None,
) -> "ApprovalRequest":
    """A person, or another agent, answers an open request (#23): approve
    (optionally with a note) or reply with text. The task stops being
    'Waiting on you'; agent statuses do not change (K1.3). The asking agent
    is woken with an `approval.answered` dispatch (#27).

    Compare and set on `state='open'`: a double click or a retried MCP call
    finds the request already answered and returns it as it is, with the
    first answer (CLAUDE.md, "Idempotency"). An agent may not answer its
    own request: the point is that someone else decides.

    Raises InvalidApprovalAnswer, ApprovalRequestNotFound (also for another
    workspace), CannotAnswerOwnRequest, ApprovalRequestSuperseded when
    the agent has asked again since, or ApprovalRequestWithdrawn when the
    agent was archived (K109); then nothing changes.
    """
    answer = normalize_answer(text, approve=approve)
    if not approve and choices:
        raise InvalidApprovalAnswer("A reply takes no choices.")
    with transaction.atomic():
        request = approval_gateway.find_request(workspace_id, request_id)
        if request is None:
            raise ApprovalRequestNotFound()
        check_acting_board.execute(actor, request.task.column.board_id)
        if actor.is_agent and actor.id == request.agent_id:
            raise CannotAnswerOwnRequest()
        # K269: an approval of a request with options records which; none
        # given is the recommended one. A reply chooses none.
        chosen = (
            normalize_choices(choices, request.options, multiple=request.multiple)
            if approve
            else ()
        )
        if approval_gateway.answer_open(request_id, answer, actor, chosen):
            # The question travels with the answer, so the timeline shows
            # them as one exchange even after the agent asks again.
            answered = activity_gateway.record(
                request.task_id,
                ActivityKind.APPROVED
                if answer.state == ApprovalState.APPROVED
                else ActivityKind.REPLIED,
                actor,
                text=answer.text,
                payload=_answered_payload(
                    request, chosen, _answered_for(workspace_id, request, actor)
                ),
            )
            # Wake the asking agent (#27). Only the call that wins the compare
            # and set gets here, so a double click dispatches once; the job
            # is enqueued on commit (dispatch_to_agent).
            trigger_agents.execute(
                actor,
                DispatchEvent.APPROVAL_ANSWERED,
                request.task_id,
                [request.agent_id],
                McpHint(tool="get_approval_request", arguments={"request_id": request_id}),
                activity=activity_entry(answered),
            )
            task_changed(request.task_id)
            return approval_gateway.get_request(request_id)
        current = approval_gateway.get_request(request_id)
        if current.state == ApprovalState.SUPERSEDED:
            raise ApprovalRequestSuperseded()
        if current.state == ApprovalState.WITHDRAWN:
            raise ApprovalRequestWithdrawn()
        return current


def _answered_for(workspace_id: int, request: "ApprovalRequest", actor: Actor) -> Person | None:
    """K413 (D1): the person the request asked, when someone else answers
    it while that person could still have; None otherwise."""
    person = recipients(workspace_id, [request]).get(request.pk)
    if person is None or actor == Actor.person(person.id):
        return None
    return person


def _answered_payload(
    request: "ApprovalRequest", chosen: tuple[str, ...], answered_for: Person | None
) -> Payload:
    payload: Payload = {
        "request_id": request.pk,
        "question": request.question,
        "agent": named(request.agent_id, request.agent.name),
    }
    # K413: "approved for Ana", by her name then.
    if answered_for is not None:
        payload["for"] = named(answered_for.id, answered_for.display_name)
    # The chosen options by key and label, so the timeline and the inbox
    # read the choice without the request. Absent without options.
    if chosen:
        payload["choices"] = [
            {"key": option.key, "label": option.label}
            for option in keyed_options(request.options)
            if option.key in chosen
        ]
    return payload
