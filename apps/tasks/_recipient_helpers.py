"""Test helper (K413): a request an agent asked of one person, and ways to
take that person's reach away, as the read use cases see it."""

from dataclasses import dataclass

from django.contrib.auth import get_user_model

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardMemberFactory
from apps.boards.models import BoardMember
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import request_approval
from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.people import build_person
from apps.workspaces.factories import MembershipFactory
from apps.workspaces.models import Membership


@dataclass(frozen=True)
class Directed:
    workspace_id: int
    board_id: int
    task_id: int
    request_id: int
    person: Person


def directed_request(*, private: bool = False) -> Directed:
    """A task with an open request asked of "Ana Souza", a member of its
    workspace; with `private`, the board is private and Ana a member of it."""
    task = TaskFactory.create()
    board = task.column.board
    ana = MembershipFactory.create(
        workspace=board.workspace, user__first_name="Ana", user__last_name="Souza"
    ).user
    if private:
        board.visibility = "private"
        board.save(update_fields=["visibility"])
        BoardMemberFactory.create(board=board, person=ana)
    agent = AgentFactory.create(board=board)
    request = request_approval.execute(
        Actor.agent(agent.id), board.workspace_id, task.id, "Go?", None, "e1", to_person_id=ana.pk
    )
    person = build_person(ana.pk, ana.first_name, ana.last_name, ana.username)
    return Directed(board.workspace_id, board.pk, task.id, request.pk, person)


def deactivate(directed: Directed) -> None:
    get_user_model().objects.filter(pk=directed.person.id).update(is_active=False)


def leave_workspace(directed: Directed) -> None:
    remove_from_workspace(directed.person.id)


def remove_from_workspace(person_id: int) -> None:
    """As if the person left: their membership is gone, their account
    stays."""
    Membership.objects.filter(user_id=person_id).delete()


def leave_board(directed: Directed) -> None:
    BoardMember.objects.filter(board_id=directed.board_id, person_id=directed.person.id).delete()


def join_board(directed: Directed) -> None:
    BoardMemberFactory.create(board_id=directed.board_id, person_id=directed.person.id)
