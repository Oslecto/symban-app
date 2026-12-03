"""Shared by the task read use cases: an approval request as the wait box,
list_waiting and get_approval_request show it."""

from collections.abc import Iterable
from typing import TYPE_CHECKING

from apps.boards.gateways import board_access_gateway
from apps.tasks.domain.answered import ApprovalDetails
from apps.tasks.domain.approvals import keyed_options
from apps.tasks.domain.cards import WaitingRequest
from apps.tasks.domain.timeline import ActivityAuthor, agent_author, person_author
from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.people import build_person, display_name
from apps.workspaces.gateways import membership_gateway

if TYPE_CHECKING:
    from apps.tasks.models import ApprovalRequest


def recipients(workspace_id: int, requests: Iterable["ApprovalRequest"]) -> dict[int, Person]:
    """K413 (D4): the person each request asked, by request id, while they
    can still answer it: active in the workspace and opening the request's
    board. One who cannot (left, deactivated, taken off a private board)
    is left out, so the request reads as asked of anyone; it is theirs
    again if they come back. Read each time, never stored. Needs each
    request's recipient and task column loaded (approval_gateway); a few
    queries per distinct recipient, none without one."""
    opened: dict[int, set[int]] = {}
    found: dict[int, Person] = {}
    for request in requests:
        user = request.recipient
        if user is None:
            continue
        if user.pk not in opened:
            opened[user.pk] = _opened_boards(workspace_id, user.pk)
        if request.task.column.board_id in opened[user.pk]:
            found[request.pk] = build_person(
                user.pk, user.first_name, user.last_name, user.username
            )
    return found


def _opened_boards(workspace_id: int, person_id: int) -> set[int]:
    if not membership_gateway.is_active_member(workspace_id, person_id):
        return set()
    return board_access_gateway.accessible_board_ids(workspace_id, person_id)


def waiting_request(request: "ApprovalRequest", *, to: Person | None) -> WaitingRequest:
    return WaitingRequest(
        id=request.pk,
        question=request.question,
        action_label=request.action_label,
        agent_id=request.agent_id,
        agent_name=request.agent.name,
        options=keyed_options(request.options),
        multiple=request.multiple,
        to=to,
        lost_to=_lost_to(request, to),
    )


def _lost_to(request: "ApprovalRequest", to: Person | None) -> str:
    """K413 (D4): who was asked but no longer could answer, for the wait
    box's notice; "" when the request reaches its person or asked anyone.
    The UI only: the MCP reads never name them (`to` is null)."""
    user = request.recipient
    if to is not None or user is None:
        return ""
    return display_name(user.first_name, user.last_name, user.username)


def _answered_by(request: "ApprovalRequest") -> ActivityAuthor | None:
    # Both are None while open or superseded, and once the one who
    # answered is deleted (on_delete=SET_NULL).
    if request.answered_by_agent is not None:
        agent = request.answered_by_agent
        return agent_author(agent.pk, agent.name, agent.color)
    if request.answered_by_person is not None:
        user = request.answered_by_person
        return person_author(build_person(user.pk, user.first_name, user.last_name, user.username))
    return None


def approval_details(request: "ApprovalRequest", *, to: Person | None) -> ApprovalDetails:
    """Needs the request's agent and answerers loaded (approval_gateway).
    `to`: the request's entry of `recipients`."""
    return ApprovalDetails(
        id=request.pk,
        task_id=request.task_id,
        task_key=request.task.key,
        agent_id=request.agent_id,
        agent_name=request.agent.name,
        question=request.question,
        action_label=request.action_label,
        state=request.state,
        answer=request.answer,
        answered_by=_answered_by(request),
        created_at=request.created_at,
        answered_at=request.answered_at,
        options=keyed_options(request.options),
        multiple=request.multiple,
        choices=tuple(request.choices),
        to=to,
    )
