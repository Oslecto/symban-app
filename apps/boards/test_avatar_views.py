"""K219.4: the board card draws each assignee's image through the one avatar
partial, keeps the initials without one, names the status in the hidden text
and in the tooltip data, and reads the images with the queries it already
makes."""

import re
from uuid import uuid4

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._page_helpers import board_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks._status_via_helpers import oauth_auth, token_auth
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import assign_task, create_task, set_agent_status
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory, a_person
from core import request_credential


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def _board(person: User) -> tuple[int, int, int]:
    """(workspace id, board id, first column id)."""
    workspace_id = person.membership.workspace_id
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    return workspace_id, board.id, list_columns.execute(workspace_id, board.id)[0].id


def _task(workspace_id: int, column_id: int, title: str = "Call Acme") -> int:
    return create_task.execute(workspace_id, column_id, TaskData(title=title), actor=a_person()).id


def _assign(workspace_id: int, task_id: int, actor: Actor) -> None:
    assign_task.execute(workspace_id, task_id, actor, actor=actor)


def _card(html: str, task_id: int) -> str:
    card = html[html.index(f'data-task="{task_id}"') :]
    return card[: card.index("</article>")]


def _avatar(card: str, key: str) -> str:
    """The card's avatar of `key` ("agent:3"), up to the next avatar."""
    pieces = re.split(r"(?=<span [^>]*data-assignee)", card)
    return next(p for p in pieces if f'data-assignee="{key}"' in p.split(">", 1)[0])


@pytest.mark.integration
@pytest.mark.django_db
class TestCardAvatars:
    def test_an_agent_and_a_person_with_an_image_show_it_without_alt_text(
        self, client: Client, person: User
    ) -> None:
        workspace_id, board_id, column_id = _board(person)
        task_id = _task(workspace_id, column_id)
        agent = AgentFactory.create(workspace_id=workspace_id, name="Design", image_id=uuid4())
        _assign(workspace_id, task_id, Actor.agent(agent.id))
        set_agent_status.execute(Actor.agent(agent.id), task_id, AgentStatus.WORKING)
        person.membership.image_id = uuid4()
        person.membership.save()
        _assign(workspace_id, task_id, Actor.person(person.id))
        client.force_login(person)

        card = _card(client.get(board_page(board_id)).content.decode(), task_id)

        designed = _avatar(card, f"agent:{agent.id}")
        assert f'<img src="/avatars/{agent.image_id}.webp" alt=""' in designed
        assert "av-photo" in designed
        assert "rounded-[7px]" in designed
        # The status dot stays on the photo.
        assert '<span class="avatar-signal st-working" aria-hidden="true"></span>' in designed
        mine = _avatar(card, f"person:{person.id}")
        assert f'<img src="/avatars/{person.membership.image_id}.webp" alt=""' in mine
        assert "rounded-full" in mine

    def test_without_an_image_the_avatar_keeps_its_initials_and_color(
        self, client: Client, person: User
    ) -> None:
        workspace_id, board_id, column_id = _board(person)
        task_id = _task(workspace_id, column_id)
        agent = AgentFactory.create(workspace_id=workspace_id, name="Review", color="green")
        _assign(workspace_id, task_id, Actor.agent(agent.id))
        client.force_login(person)

        card = _card(client.get(board_page(board_id)).content.decode(), task_id)

        reviewer = _avatar(card, f"agent:{agent.id}")
        assert "<img" not in reviewer
        assert "av-photo" not in reviewer
        assert "background-color: var(--agent-green)" in reviewer
        assert re.search(r">R\s*<", reviewer)

    def test_each_avatar_carries_its_name_and_status_for_the_tooltip(
        self, client: Client, person: User
    ) -> None:
        workspace_id, board_id, column_id = _board(person)
        task_id = _task(workspace_id, column_id)
        design = AgentFactory.create(workspace_id=workspace_id, name="Design")
        dev = AgentFactory.create(workspace_id=workspace_id, name="Dev")
        _assign(workspace_id, task_id, Actor.agent(design.id))
        _assign(workspace_id, task_id, Actor.agent(dev.id))
        set_agent_status.execute(Actor.agent(design.id), task_id, AgentStatus.WORKING)
        set_agent_status.execute(Actor.agent(dev.id), task_id, AgentStatus.ERROR)
        client.force_login(person)

        card = _card(client.get(board_page(board_id)).content.decode(), task_id)

        assert 'data-tip="Design · Working"' in _avatar(card, f"agent:{design.id}")
        assert 'data-tip="Dev · Error"' in _avatar(card, f"agent:{dev.id}")
        # Screen readers hear the status in the card's hidden text.
        assert "Assignees: Design (working), Dev (error)</span>" in card

    def test_the_plus_n_bubble_lists_the_hidden_assignees_for_the_tooltip(
        self, client: Client, person: User
    ) -> None:
        workspace_id, board_id, column_id = _board(person)
        task_id = _task(workspace_id, column_id)
        agents = [
            AgentFactory.create(workspace_id=workspace_id, name=name)
            for name in ("Design", "Dev", "Review", "Product", "Ops")
        ]
        for agent in agents:
            _assign(workspace_id, task_id, Actor.agent(agent.id))
        set_agent_status.execute(Actor.agent(agents[3].id), task_id, AgentStatus.WORKING)
        client.force_login(person)

        card = _card(client.get(board_page(board_id)).content.decode(), task_id)

        overflow = re.search(r"<span [^>]*data-assignee-overflow=[^>]*>", card)
        assert overflow is not None
        assert 'data-tip="Product · Working\nOps"' in overflow[0]

    def test_a_signalling_agent_says_whose_connection_runs_it(
        self, client: Client, person: User
    ) -> None:
        # K240.2 (approval #221, decisions 1-3): the who-tip's second line
        # and the card's hidden text; a stopped agent says nothing.
        workspace_id, board_id, column_id = _board(person)
        task_id = _task(workspace_id, column_id)
        design, dev, ops = (
            AgentFactory.create(workspace_id=workspace_id, name=name)
            for name in ("Design", "Dev", "Ops")
        )
        rita = UserFactory.create(first_name="Rita", last_name="Moraes")
        for agent, status, auth in (
            (design, AgentStatus.WORKING, oauth_auth(workspace_id, rita.pk)),
            (dev, AgentStatus.ERROR, token_auth(workspace_id, "Claude desktop")),
            (ops, AgentStatus.STOPPED, oauth_auth(workspace_id, rita.pk)),
        ):
            _assign(workspace_id, task_id, Actor.agent(agent.id))
            with request_credential.bound(auth):
                set_agent_status.execute(Actor.agent(agent.id), task_id, status)
        client.force_login(person)

        card = _card(client.get(board_page(board_id)).content.decode(), task_id)

        assert 'data-tip-via="via Rita Moraes"' in _avatar(card, f"agent:{design.id}")
        assert 'data-tip-via="via token Claude desktop"' in _avatar(card, f"agent:{dev.id}")
        assert "data-tip-via" not in _avatar(card, f"agent:{ops.id}")
        assert (
            "Assignees: Design (working, via Rita Moraes), "
            "Dev (error, via token Claude desktop), Ops</span>"
        ) in card

    def test_the_plus_n_bubble_pairs_each_hidden_line_with_its_via(
        self, client: Client, person: User
    ) -> None:
        workspace_id, board_id, column_id = _board(person)
        task_id = _task(workspace_id, column_id)
        agents = [
            AgentFactory.create(workspace_id=workspace_id, name=name)
            for name in ("Design", "Dev", "Review", "Product", "Ops")
        ]
        for agent in agents:
            _assign(workspace_id, task_id, Actor.agent(agent.id))
        with request_credential.bound(token_auth(workspace_id, "")):
            set_agent_status.execute(Actor.agent(agents[4].id), task_id, AgentStatus.WORKING)
        client.force_login(person)

        card = _card(client.get(board_page(board_id)).content.decode(), task_id)

        overflow = re.search(r"<span [^>]*data-assignee-overflow=[^>]*>", card)
        assert overflow is not None
        assert 'data-tip="Product\nOps · Working"' in overflow[0]
        assert 'data-tip-via="\nvia workspace token"' in overflow[0]

    def test_the_board_reads_images_without_a_query_per_avatar(
        self, client: Client, person: User
    ) -> None:
        workspace_id, board_id, column_id = _board(person)
        client.force_login(person)
        task_id = _task(workspace_id, column_id)
        _assign(workspace_id, task_id, Actor.person(person.id))
        with CaptureQueriesContext(connection) as one:
            client.get(board_page(board_id))

        for n in range(4):
            other = _task(workspace_id, column_id, f"T{n}")
            member = MembershipFactory.create(workspace_id=workspace_id, image_id=uuid4()).user
            agent = AgentFactory.create(workspace_id=workspace_id, image_id=uuid4())
            _assign(workspace_id, other, Actor.person(member.id))
            _assign(workspace_id, other, Actor.agent(agent.id))
            # K240.2: each through its own person's connection, read with
            # the assignees.
            with request_credential.bound(oauth_auth(workspace_id)):
                set_agent_status.execute(Actor.agent(agent.id), other, AgentStatus.WORKING)
        with CaptureQueriesContext(connection) as many:
            html = client.get(board_page(board_id)).content.decode()

        assert html.count('<img src="/avatars/') == 8
        assert html.count("data-tip-via=") == 4
        assert len(many) == len(one)

    def test_the_board_loads_the_tooltip_script(self, client: Client, person: User) -> None:
        _, board_id, _ = _board(person)
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        assert '<script src="/static/tasks/who_tip.js" defer></script>' in html
