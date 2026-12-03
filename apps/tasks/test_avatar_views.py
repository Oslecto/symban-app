"""K219.4: the task modal draws people and agents through the one avatar
partial: the assignees, the timeline, the comment box and the mention
chips, with the image when there is one and the initials otherwise."""

import re
from uuid import uuid4

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_comment, assign_task, create_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person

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


def _with_photo(user: User) -> str:
    user.membership.image_id = uuid4()
    user.membership.save()
    return f'<img src="/avatars/{user.membership.image_id}.webp" alt=""'


def _modal(client: Client, task_id: int) -> str:
    response = client.get(f"/t/{task_id}/", headers=HTMX)
    assert response.status_code == 200
    return response.content.decode()


def _section(html: str, start: str, end: str) -> str:
    part = html[html.index(start) :]
    return part[: part.index(end)]


def _bubbles(html: str) -> list[str]:
    timeline = _section(html, '<ol id="task-timeline"', "</ol>")
    return re.findall(r'<li class="tl-item"[^>]*data-look="bubble".*?</li>', timeline, re.S)


@pytest.mark.integration
@pytest.mark.django_db
class TestModalAvatars:
    def test_assignees_show_the_image_or_the_initials(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", image_id=uuid4())
        review = AgentFactory.create(workspace_id=workspace_id, name="Review", color="green")
        photo = _with_photo(person)
        for actor in (Actor.agent(design.id), Actor.agent(review.id), Actor.person(person.id)):
            assign_task.execute(workspace_id, task_id, actor, actor=actor)
        client.force_login(person)

        rail = _section(_modal(client, task_id), '<section id="assignees"', "</ul>")

        assert f'<img src="/avatars/{design.image_id}.webp" alt=""' in rail
        assert photo in rail
        assert rail.count("<img ") == 2
        assert "background-color: var(--agent-green)" in rail
        assert re.search(
            r'aria-hidden="true" style="background-color: var\(--agent-green\)">R', rail
        )

    def test_the_timeline_shows_each_authors_image(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", image_id=uuid4())
        photo = _with_photo(person)
        add_comment.execute(workspace_id, task_id, "Prototype is up", actor=Actor.agent(design.id))
        add_comment.execute(workspace_id, task_id, "Approved", actor=Actor.person(person.id))
        add_comment.execute(workspace_id, task_id, "No photo here", actor=a_person())
        client.force_login(person)

        agents, mine, other = _bubbles(_modal(client, task_id))

        assert f'<img src="/avatars/{design.image_id}.webp" alt=""' in agents
        assert "rounded-[7px]" in agents
        assert photo in mine
        assert "<img " not in other

    def test_the_comment_box_shows_the_readers_photo(
        self, client: Client, person: User, task_id: int
    ) -> None:
        photo = _with_photo(person)
        client.force_login(person)

        box = _section(_modal(client, task_id), '<form id="comment-form"', "<textarea")

        assert photo in box

    def test_a_mention_chip_shows_the_image(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", image_id=uuid4())
        photo = _with_photo(person)
        add_comment.execute(
            workspace_id,
            task_id,
            f"@[Design](agent:{design.id}) and @[me](person:{person.id})",
            actor=a_person(),
        )
        client.force_login(person)

        [bubble] = _bubbles(_modal(client, task_id))

        assert (
            f'<span class="mention-av"><img src="/avatars/{design.image_id}.webp" alt="" '
            'loading="lazy"></span>Design'
        ) in bubble
        assert f'<span class="mention-av">{photo} loading="lazy"></span>' in bubble

    def test_the_timeline_reads_images_without_a_query_per_author(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        client.force_login(person)
        add_comment.execute(workspace_id, task_id, "first", actor=Actor.person(person.id))
        with CaptureQueriesContext(connection) as one:
            _modal(client, task_id)

        for n in range(4):
            member = MembershipFactory.create(workspace_id=workspace_id, image_id=uuid4()).user
            agent = AgentFactory.create(workspace_id=workspace_id, image_id=uuid4())
            add_comment.execute(workspace_id, task_id, f"p{n}", actor=Actor.person(member.id))
            add_comment.execute(workspace_id, task_id, f"a{n}", actor=Actor.agent(agent.id))
            for actor in (Actor.person(member.id), Actor.agent(agent.id)):
                assign_task.execute(workspace_id, task_id, actor, actor=actor)
        with CaptureQueriesContext(connection) as many:
            html = _modal(client, task_id)

        assert html.count('<img src="/avatars/') >= 16
        assert len(many) == len(one)
