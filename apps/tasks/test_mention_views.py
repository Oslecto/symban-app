"""K115.6: the task modal carries who the @ autocomplete offers
(tasks/mentions.js): the workspace's people and the active agents of the
task's board, as JSON, with each one's avatar drawn by tasks/_avatar.html."""

import json
import re
from uuid import uuid4

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory, a_person

HTMX = {"HX-Request": "true"}


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(
        workspace=WorkspaceFactory.create(), user=UserFactory.create(first_name="Ana")
    ).user


@pytest.fixture
def board_id(person: User) -> int:
    return create_board.execute(person.membership.workspace_id, BoardData(name="Sales")).id


@pytest.fixture
def task_id(person: User, board_id: int) -> int:
    workspace_id = person.membership.workspace_id
    column = list_columns.execute(workspace_id, board_id)[0]
    return create_task.execute(workspace_id, column.id, TaskData(title="Call"), actor=a_person()).id


def _modal(client: Client, task_id: int) -> str:
    response = client.get(f"/t/{task_id}/", headers=HTMX)
    assert response.status_code == 200
    return response.content.decode()


def _candidates(html: str) -> list[dict[str, object]]:
    match = re.search(
        r'<script id="mention-candidates" type="application/json">(.*?)</script>', html, re.S
    )
    assert match is not None
    loaded: list[dict[str, object]] = json.loads(match[1])
    return loaded


def _avatars(html: str) -> str:
    start = html.index('<template id="mention-avatars">')
    return html[start : html.index("</template>", start)]


@pytest.mark.integration
@pytest.mark.django_db
class TestMentionCandidates:
    def test_lists_workspace_people_then_only_active_agents_of_the_board(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        bruno = MembershipFactory.create(
            workspace=person.membership.workspace, user=UserFactory.create(first_name="Bruno")
        ).user
        MembershipFactory.create(user=UserFactory.create(first_name="Outsider"))
        design = AgentFactory.create(board_id=board_id, name="Design", color="blue")
        retired = AgentFactory.create(board_id=board_id, name="Retired")
        archive_agent.execute(workspace_id, retired.id, actor=a_person())
        other_board = create_board.execute(workspace_id, BoardData(name="Ops"))
        AgentFactory.create(board_id=other_board.id, name="Elsewhere")
        AgentFactory.create(name="Their agent")
        client.force_login(person)

        candidates = _candidates(_modal(client, task_id))

        assert candidates == [
            {"ref": f"person:{person.id}", "name": "Ana", "kind": "person", "color": ""},
            {"ref": f"person:{bruno.id}", "name": "Bruno", "kind": "person", "color": ""},
            {"ref": f"agent:{design.id}", "name": "Design", "kind": "agent", "color": "blue"},
        ]

    def test_draws_each_avatar_with_the_avatar_partial(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        person.membership.image_id = uuid4()
        person.membership.save()
        design = AgentFactory.create(board_id=board_id, name="Design", color="green")
        client.force_login(person)

        avatars = _avatars(_modal(client, task_id))

        assert f'data-ref="person:{person.id}"' in avatars
        assert f'<img src="/avatars/{person.membership.image_id}.webp" alt=""' in avatars
        assert re.search(
            rf'data-ref="agent:{design.id}"><span [^>]*rounded-\[5px\][^>]*'
            r"background-color: var\(--agent-green\)[^>]*>D<",
            avatars,
        )

    def test_a_name_cannot_close_the_json_script(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        AgentFactory.create(board_id=board_id, name="</script><b>x")
        client.force_login(person)

        html = _modal(client, task_id)

        assert "</script><b>x" not in html
        assert [c["name"] for c in _candidates(html)][-1] == "</script><b>x"

    def test_the_textareas_ask_for_the_autocomplete(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = _modal(client, task_id)

        assert re.search(r'<textarea id="comment-text"[^>]* data-mention[\s>]', html)
        assert re.search(r'<textarea id="task-description-input"[^>]* data-mention[\s>]', html)
        assert '<p id="mention-live" class="sr-only" aria-live="polite"></p>' in html
