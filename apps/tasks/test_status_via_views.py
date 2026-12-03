"""K240.2 (approval #221, decisions 2-4): the task modal says whose
connection runs an agent, under "Working since" and on the timeline's
status entries, never another workspace's."""

import re

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks._status_via_helpers import oauth_auth, token_auth
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import add_comment, assign_task, create_task, set_agent_status
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory, a_person
from core import request_credential

HTMX = {"HX-Request": "true"}


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def task_id(person: User) -> int:
    workspace_id = person.membership.workspace_id
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    column = list_columns.execute(workspace_id, board.id)[0]
    return create_task.execute(workspace_id, column.id, TaskData(title="Call"), actor=a_person()).id


@pytest.fixture
def rita(db: None) -> User:
    return UserFactory.create(first_name="Rita", last_name="Moraes")


def _agent_set(
    person: User, task_id: int, name: str, status: AgentStatus, auth: AuthContext
) -> Actor:
    """An agent of the workspace on the task, its status set through `auth`."""
    workspace_id = person.membership.workspace_id
    agent = Actor.agent(AgentFactory.create(workspace_id=workspace_id, name=name).pk)
    assign_task.execute(workspace_id, task_id, agent, actor=agent)
    with request_credential.bound(auth):
        set_agent_status.execute(agent, task_id, status)
    return agent


def _modal(client: Client, task_id: int) -> str:
    response = client.get(f"/t/{task_id}/", headers=HTMX)
    assert response.status_code == 200
    return response.content.decode()


def _section(html: str, start: str, end: str) -> str:
    part = html[html.index(start) :]
    return part[: part.index(end)]


def _chip(html: str, name: str) -> str:
    assignees = _section(html, '<section id="assignees"', "</ul>")
    return next(li for li in assignees.split("<li ")[1:] if f">{name}</span>" in li)


def _text(markup: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup)).strip()


def _status_lines(html: str) -> list[str]:
    """Each status entry's line, up to its time."""
    timeline = _section(html, '<ol id="task-timeline"', "</ol>")
    events = timeline.split('<li class="tl-item')[1:]
    return [
        _text(li.split(">", 1)[1].split("<time", 1)[0])
        for li in events
        if 'data-kind="status_changed"' in li
    ]


@pytest.mark.integration
@pytest.mark.django_db
class TestModalAssignees:
    def test_a_signalling_agent_says_whose_connection_under_its_status(
        self, client: Client, person: User, task_id: int, rita: User
    ) -> None:
        workspace_id = person.membership.workspace_id
        _agent_set(person, task_id, "Dev", AgentStatus.WORKING, oauth_auth(workspace_id, rita.pk))
        _agent_set(
            person, task_id, "Ops", AgentStatus.ERROR, token_auth(workspace_id, "Claude desktop")
        )
        _agent_set(person, task_id, "Design", AgentStatus.STOPPED, oauth_auth(workspace_id))
        client.force_login(person)

        html = _modal(client, task_id)

        dev = _chip(html, "Dev")
        assert dev.index("Working since") < dev.index(">via Rita Moraes</span>")
        assert ">via token Claude desktop</span>" in _chip(html, "Ops")
        assert "via " not in _chip(html, "Design")


@pytest.mark.integration
@pytest.mark.django_db
class TestTimeline:
    def test_status_entries_say_whose_connection_and_nothing_else_does(
        self, client: Client, person: User, task_id: int, rita: User
    ) -> None:
        workspace_id = person.membership.workspace_id
        auth = oauth_auth(workspace_id, rita.pk)
        dev = _agent_set(person, task_id, "Dev", AgentStatus.WORKING, auth)
        with request_credential.bound(auth):
            add_comment.execute(workspace_id, task_id, "on it", actor=dev)
        client.force_login(person)

        html = _modal(client, task_id)

        assert _status_lines(html) == ["Dev is now working · via Rita Moraes ·"]
        # The assignee chip and the status entry; the comment names nobody.
        assert html.count("via Rita Moraes") == 2

    def test_a_connection_of_another_workspace_is_never_named(
        self, client: Client, person: User, task_id: int
    ) -> None:
        eve = UserFactory.create(first_name="Eve", last_name="Outsider")
        foreign = oauth_auth(WorkspaceFactory.create().pk, eve.pk)
        _agent_set(person, task_id, "Dev", AgentStatus.WORKING, foreign)
        client.force_login(person)

        html = _modal(client, task_id)

        assert _status_lines(html) == ["Dev is now working ·"]
        assert "Outsider" not in html

    def test_reads_every_connection_without_a_query_per_entry(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        client.force_login(person)
        _agent_set(person, task_id, "A0", AgentStatus.WORKING, oauth_auth(workspace_id))
        with CaptureQueriesContext(connection) as one:
            _modal(client, task_id)

        for n in range(1, 5):
            _agent_set(person, task_id, f"A{n}", AgentStatus.WORKING, oauth_auth(workspace_id))
        with CaptureQueriesContext(connection) as many:
            html = _modal(client, task_id)

        lines = _status_lines(html)
        assert len(lines) == 5
        assert all("· via " in line for line in lines)
        assert len(many) == len(one)
