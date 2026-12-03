from django.http import HttpRequest

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_reach
from apps.boards.domain.access import Viewer
from apps.workspaces.usecases import get_current_workspace
from core.people import person_from_user


def current_workspace_id(request: HttpRequest) -> int:
    """The signed-in person's workspace, created on first use.

    Only for views behind LoginRequiredMiddleware, which guarantees a
    signed-in user.
    """
    person = person_from_user(request.user)
    assert person is not None
    return get_current_workspace.execute(person).pk


def current_actor(request: HttpRequest) -> Actor:
    """The signed-in person as the actor use cases receive. Same guarantee
    as current_workspace_id: only behind LoginRequiredMiddleware."""
    person = person_from_user(request.user)
    assert person is not None
    return Actor.person(person.id)


def current_viewer(request: HttpRequest) -> Viewer:
    """The signed-in person as the access checks see them (K395.4): the
    same Viewer an MCP credential gives, so a page and a tool open the
    same boards. Same guarantee as current_workspace_id."""
    return Viewer(current_workspace_id(request), person_id=request.user.pk)


def reachable_board_ids(request: HttpRequest) -> set[int]:
    """The boards the signed-in person opens: the `within` of every list a
    page shows (K395.4)."""
    return check_reach.board_ids(current_viewer(request))
