"""The open board's notifications (K232.2, K241): GET
/b/<id>/notifications/ tells the browser what to notify about on the board
the person has open, with or without a card over it: the mentions of them
and the open approval requests on any of its cards, through
list_board_mentions and list_waiting. What the browser does with it
(cursor, lock, Notification, sound) is notify.js's job, proved in node and
in a browser."""

from dataclasses import dataclass

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._page_helpers import board_page, card_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns, update_board
from apps.tasks._mention_helpers import token
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_comment, answer_approval, create_task, request_approval
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory
from core.rich_text import MentionRef


@dataclass(frozen=True)
class Scene:
    """`me` (notifications on) has the board Sales open; `them` writes on
    its cards `here` and `there` and on `away`, a card of the board Ops;
    the agent Scout works Sales."""

    me: User
    them: Actor
    scout: Actor
    workspace_id: int
    board_id: int
    here: int
    here_key: str
    there: int
    there_key: str
    away: int
    away_board: int

    def mention_me(self, task_id: int, text: str) -> int:
        mention = token(MentionRef("person", self.me.pk), "Old label")
        return add_comment.execute(
            self.workspace_id, task_id, f"{mention} {text}", actor=self.them
        ).id

    def ask(
        self, task_id: int, question: str, event_id: str = "e1", agent: Actor | None = None
    ) -> int:
        return request_approval.execute(
            agent or self.scout, self.workspace_id, task_id, question, None, event_id
        ).pk

    def url(self) -> str:
        return f"/b/{self.board_id}/notifications/"


@pytest.fixture
def scene(db: None) -> Scene:
    workspace_id = WorkspaceFactory.create().id
    me = MembershipFactory.create(
        workspace_id=workspace_id,
        user__first_name="Mia",
        user__last_name="",
        notify_browser=True,
        notify_sound=False,
    ).user
    them = Actor.person(
        MembershipFactory.create(
            workspace_id=workspace_id, user__first_name="Ana", user__last_name=""
        ).user_id
    )
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    scout = Actor.agent(AgentFactory.create(board=board, name="Scout").pk)
    column = list_columns.execute(workspace_id, board.id)[0].id
    here = create_task.execute(workspace_id, column, TaskData(title="Renew the plan"), actor=them)
    there = create_task.execute(workspace_id, column, TaskData(title="Other"), actor=them)
    ops = create_board.execute(workspace_id, BoardData(name="Ops"))
    away = create_task.execute(
        workspace_id,
        list_columns.execute(workspace_id, ops.id)[0].id,
        TaskData(title="Away"),
        actor=them,
    )
    return Scene(
        me,
        them,
        scout,
        workspace_id,
        board.id,
        here.id,
        here.key,
        there.id,
        there.key,
        away.id,
        ops.id,
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardNotifications:
    def test_lists_the_mentions_and_open_requests_on_every_card_of_the_board(
        self, client: Client, scene: Scene
    ) -> None:
        entry = scene.mention_me(scene.here, "can you look?")
        scene.mention_me(scene.away, "not this board")
        request = scene.ask(scene.there, "Ship it?")
        ops_agent = Actor.agent(AgentFactory.create(board_id=scene.away_board, name="Ops bot").pk)
        scene.ask(scene.away, "Not here?", event_id="e2", agent=ops_agent)
        client.force_login(scene.me)

        response = client.get(scene.url())

        assert response.status_code == 200
        assert response.json() == {
            "board_id": scene.board_id,
            "board_name": "Sales",
            "browser": True,
            "sound": False,
            "mentions": [
                {
                    "id": entry,
                    "task_id": scene.here,
                    "task_key": scene.here_key,
                    "task_title": "Renew the plan",
                    "author": "Ana",
                    "preview": "@Mia can you look?",
                    "url": f"{card_page(scene.here)}#entry-{entry}",
                }
            ],
            "approvals": [
                {
                    "id": request,
                    "task_id": scene.there,
                    "task_key": scene.there_key,
                    "task_title": "Other",
                    "agent": "Scout",
                    "question": "Ship it?",
                    "url": card_page(scene.there),
                }
            ],
        }

    def test_an_answered_request_is_left_out(self, client: Client, scene: Scene) -> None:
        request = scene.ask(scene.here, "Ship it?")
        answer_approval.execute(
            Actor.person(scene.me.pk), scene.workspace_id, request, approve=True, text=None
        )
        client.force_login(scene.me)

        body = client.get(scene.url()).json()

        assert (body["mentions"], body["approvals"]) == ([], [])

    def test_notifications_and_sound_off_answers_204(self, client: Client, scene: Scene) -> None:
        scene.mention_me(scene.here, "look")
        scene.me.membership.notify_browser = False
        scene.me.membership.save()
        client.force_login(scene.me)

        response = client.get(scene.url())

        assert (response.status_code, response.content) == (204, b"")

    def test_the_sound_alone_still_answers(self, client: Client, scene: Scene) -> None:
        """K238.2: the chime does not need browser notifications."""
        entry = scene.mention_me(scene.here, "look")
        scene.me.membership.notify_browser = False
        scene.me.membership.notify_sound = True
        scene.me.membership.save()
        client.force_login(scene.me)

        response = client.get(scene.url())

        assert response.status_code == 200
        body = response.json()
        assert (body["browser"], body["sound"]) == (False, True)
        assert [mention["id"] for mention in body["mentions"]] == [entry]

    def test_an_archived_board_answers_204(self, client: Client, scene: Scene) -> None:
        scene.mention_me(scene.here, "look")
        update_board.execute(scene.workspace_id, scene.board_id, archived=True)
        client.force_login(scene.me)

        response = client.get(scene.url())

        assert (response.status_code, response.content) == (204, b"")

    def test_a_board_of_another_workspace_is_404(self, client: Client, scene: Scene) -> None:
        stranger = MembershipFactory.create(notify_browser=True).user
        client.force_login(stranger)

        assert client.get(scene.url()).status_code == 404

    def test_signed_out_is_sent_to_sign_in(self, client: Client, scene: Scene) -> None:
        response = client.get(scene.url())

        assert response.status_code == 302
        assert response["Location"].startswith(reverse("core:login"))

    def test_only_get(self, client: Client, scene: Scene) -> None:
        client.force_login(scene.me)

        assert client.post(scene.url()).status_code == 405


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardLoadsNotifications:
    def test_the_board_loads_the_script_with_where_to_read(
        self, client: Client, scene: Scene
    ) -> None:
        client.force_login(scene.me)

        html = client.get(board_page(scene.board_id)).content.decode()

        assert 'src="/static/js/chime.js" defer' in html
        assert (
            f'<script src="/static/js/notify.js" data-person="{scene.me.pk}" '
            f'data-board="{scene.board_id}" data-url="/b/{scene.board_id}/notifications/" '
            'data-icon="/static/apple-touch-icon.png" defer></script>'
        ) in html

    def test_the_mentions_panel_links_to_the_notification_settings(
        self, client: Client, scene: Scene
    ) -> None:
        client.force_login(scene.me)

        html = client.get(board_page(scene.board_id)).content.decode()

        assert '<a href="/settings/account/#notifications"' in html
        assert ">Notification settings</a>" in html


@pytest.mark.integration
@pytest.mark.django_db
class TestDirectedRequestNotifications:
    """K413 (D5): a request asked of one person notifies only them."""

    def _ask_of(self, scene: Scene, person_id: int) -> int:
        return request_approval.execute(
            scene.scout,
            scene.workspace_id,
            scene.here,
            "Ship it?",
            None,
            "e1",
            to_person_id=person_id,
        ).pk

    def _approval_ids(self, client: Client, scene: Scene) -> list[int]:
        return [approval["id"] for approval in client.get(scene.url()).json()["approvals"]]

    def test_the_person_asked_is_notified(self, client: Client, scene: Scene) -> None:
        request = self._ask_of(scene, scene.me.pk)
        client.force_login(scene.me)

        assert self._approval_ids(client, scene) == [request]

    def test_someone_else_is_not(self, client: Client, scene: Scene) -> None:
        self._ask_of(scene, scene.them.id)
        client.force_login(scene.me)

        assert self._approval_ids(client, scene) == []
