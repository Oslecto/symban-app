"""The board's drag and the modal's "Move to" with dependencies (K212.2): a
blocked task does not move right, through the same move_task use case as
the MCP tools."""

import re
from dataclasses import dataclass

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task, get_task, set_task_dependencies
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person

HTMX = {"HX-Request": "true"}


@dataclass(frozen=True)
class Blocked:
    """A To do / Doing / Done board: `task` in Doing depends on
    `dependency`, in To do."""

    person: User
    todo: int
    doing: int
    done: int
    task: int
    task_key: str
    dependency: int
    dependency_key: str

    def column_of(self, task_id: int) -> int:
        return get_task.execute(self.person.membership.workspace_id, task_id).column_id


@pytest.fixture
def blocked(db: None) -> Blocked:
    person = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
    workspace_id = person.membership.workspace_id
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    todo, doing, done = (c.id for c in list_columns.execute(workspace_id, board.id))
    dependency = create_task.execute(workspace_id, todo, TaskData(title="Build"), actor=a_person())
    task = create_task.execute(workspace_id, doing, TaskData(title="Ship"), actor=a_person())
    create_task.execute(workspace_id, doing, TaskData(title="Other"), actor=a_person())
    set_task_dependencies.execute(workspace_id, task.id, [dependency.id], actor=a_person())
    return Blocked(person, todo, doing, done, task.id, task.key, dependency.id, dependency.key)


def _reason(blocked: Blocked) -> str:
    return (
        f"{blocked.task_key} is blocked by {blocked.dependency_key}. It can move right once "
        f"{blocked.dependency_key} reaches Done, or after the dependency is removed "
        "(set_task_dependencies)."
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestDrag:
    def test_right_is_refused_with_the_reason_for_the_toast(
        self, client: Client, blocked: Blocked
    ) -> None:
        client.force_login(blocked.person)

        response = client.post(
            f"/t/{blocked.task}/move/", {"column_id": blocked.done, "position": 0}, headers=HTMX
        )

        assert response.status_code == 409
        assert response["Content-Type"].startswith("text/plain")
        assert response.content.decode() == _reason(blocked)
        assert blocked.column_of(blocked.task) == blocked.doing

    def test_left_and_within_its_column_move(self, client: Client, blocked: Blocked) -> None:
        client.force_login(blocked.person)

        within = client.post(
            f"/t/{blocked.task}/move/", {"column_id": blocked.doing, "position": 1}, headers=HTMX
        )
        left = client.post(
            f"/t/{blocked.task}/move/", {"column_id": blocked.todo, "position": 0}, headers=HTMX
        )

        assert (within.status_code, left.status_code) == (204, 204)
        assert blocked.column_of(blocked.task) == blocked.todo


def _move_to(html: str) -> str:
    form = re.search(r'<form id="move-to".*?</form>', html, re.S)
    assert form
    return form.group(0)


def _options(html: str) -> list[str]:
    return re.findall(r"<option [^>]*>[^<]*</option>", _move_to(html))


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveTo:
    def test_disables_the_columns_to_the_right_and_says_when_they_open(
        self, client: Client, blocked: Blocked
    ) -> None:
        client.force_login(blocked.person)

        html = client.get(f"/t/{blocked.task}/", headers=HTMX).content.decode()

        assert _options(html) == [
            f'<option value="{blocked.todo}">To do</option>',
            f'<option value="{blocked.doing}" selected>Doing</option>',
            f'<option value="{blocked.done}" disabled>Done (blocked)</option>',
        ]
        note = re.search(r'<p id="move-blocked"[^>]*>([^<]*)</p>', _move_to(html))
        assert note and note.group(1) == (
            f"Blocked by {blocked.dependency_key}: columns to the right open once it reaches Done."
        )
        assert 'aria-describedby="move-blocked"' in _move_to(html)

    def test_a_task_not_blocked_offers_every_column(self, client: Client, blocked: Blocked) -> None:
        client.force_login(blocked.person)

        html = client.get(f"/t/{blocked.dependency}/", headers=HTMX).content.decode()

        assert "disabled" not in "".join(_options(html))
        assert 'id="move-blocked"' not in html

    def test_right_is_refused_with_the_reason(self, client: Client, blocked: Blocked) -> None:
        client.force_login(blocked.person)

        response = client.post(
            f"/t/{blocked.task}/column/", {"column_id": blocked.done}, headers=HTMX
        )

        assert response.status_code == 422
        alert = re.search(
            r'<p id="move-error"[^>]*role="alert">([^<]*)</p>', response.content.decode()
        )
        assert alert and alert.group(1) == _reason(blocked)
        assert blocked.column_of(blocked.task) == blocked.doing

    def test_without_htmx_the_refusal_is_flashed(self, client: Client, blocked: Blocked) -> None:
        client.force_login(blocked.person)

        response = client.post(
            f"/t/{blocked.task}/column/", {"column_id": blocked.done}, follow=True
        )

        assert _reason(blocked) in response.content.decode()
        assert blocked.column_of(blocked.task) == blocked.doing

    def test_left_moves(self, client: Client, blocked: Blocked) -> None:
        client.force_login(blocked.person)

        response = client.post(
            f"/t/{blocked.task}/column/", {"column_id": blocked.todo}, headers=HTMX
        )

        assert response.status_code == 200
        assert blocked.column_of(blocked.task) == blocked.todo
