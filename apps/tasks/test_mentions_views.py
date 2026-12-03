"""The top bar's @ button and Mentions panel (K115.5): rendered with the
board, refreshed by its poll, and cleared by opening it, through
list_my_mentions and mark_mentions_seen_for_person."""

import re
from dataclasses import dataclass

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.boards._page_helpers import board_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks._mention_helpers import token
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_comment, create_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory
from core.rich_text import MentionRef

HTMX = {"HX-Request": "true"}


@dataclass(frozen=True)
class Scene:
    """`me` signed in on the board Sales; `them` mentions me on a task of
    the board Ops."""

    me: User
    them: Actor
    workspace_id: int
    sales: int
    ops_task: int
    ops_task_key: str

    def mention_me(self, text: str = "look") -> int:
        mention = token(MentionRef("person", self.me.pk), "Old label")
        return add_comment.execute(
            self.workspace_id, self.ops_task, f"{mention} {text}", actor=self.them
        ).id


@pytest.fixture
def scene(db: None) -> Scene:
    workspace_id = WorkspaceFactory.create().id
    me = MembershipFactory.create(
        workspace_id=workspace_id, user__first_name="Mia", user__last_name="Reis"
    ).user
    them = Actor.person(MembershipFactory.create(workspace_id=workspace_id).user_id)
    sales = create_board.execute(workspace_id, BoardData(name="Sales"))
    ops = create_board.execute(workspace_id, BoardData(name="Ops"))
    column = list_columns.execute(workspace_id, ops.id)[0]
    task = create_task.execute(workspace_id, column.id, TaskData(title="Renew"), actor=them)
    return Scene(me, them, workspace_id, sales.id, task.id, task.key)


def button(html: str) -> str:
    match = re.search(r'<span id="mentions-button".*?</span>\s*</span>', html, re.S)
    assert match, "no @ button"
    return match.group(0)


def until(html: str) -> int:
    match = re.search(r'name="until" value="(\d+)"', html)
    assert match, "no until field"
    return int(match.group(1))


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardShowsMentions:
    def test_no_mention_shows_the_button_without_a_count(
        self, client: Client, scene: Scene
    ) -> None:
        client.force_login(scene.me)

        html = client.get(board_page(scene.sales)).content.decode()

        assert '<span class="sr-only">Mentions</span>' in button(html)
        assert "data-mentions-new" not in html
        assert "No mentions yet." in html

    def test_a_mention_on_another_board_counts_and_lists(
        self, client: Client, scene: Scene
    ) -> None:
        entry = scene.mention_me()
        client.force_login(scene.me)

        html = client.get(board_page(scene.sales)).content.decode()

        assert '<span class="sr-only">Mentions, 1 new</span>' in button(html)
        assert f'href="/t/{scene.ops_task}/#entry-{entry}"' in html
        assert f"{scene.ops_task_key}</span> Renew" in html
        assert "@Mia Reis look" in html
        assert "Old label" not in html
        assert until(html) == entry

    def test_the_poll_brings_the_button_and_panel_out_of_band(
        self, client: Client, scene: Scene
    ) -> None:
        client.force_login(scene.me)
        scene.mention_me()

        response = client.get(f"/b/{scene.sales}/live/", {"v": "stale"})

        html = response.content.decode()
        assert '<span id="mentions-button" hx-swap-oob="true" data-new="1"' in html
        assert '<div id="mentions-list" hx-swap-oob="true"' in html
        assert re.search(r'<b id="mentions-new-avatar" hx-swap-oob="true"[^>]*>1</b>', html)
        assert re.search(r'<span id="mentions-new-menu" hx-swap-oob="true"[^>]*>1 new</span>', html)

    def test_below_640_the_avatar_menu_holds_them(self, client: Client, scene: Scene) -> None:
        # K408.2: the @ summary hides on a phone; the avatar shows the count
        # and its menu's Mentions item opens the same panel.
        scene.mention_me()
        client.force_login(scene.me)

        html = client.get(board_page(scene.sales)).content.decode()

        menu = html.split('id="account-menu"', 1)[1]
        assert re.search(r'<b id="mentions-new-avatar" class="[^"]* sm:hidden"[^>]*>1</b>', menu)
        assert '<button type="button" data-open-menu="#mentions"' in menu
        assert re.search(r'<span id="mentions-new-menu" class="[^"]*">1 new</span>', menu)
        assert 'data-return-focus="#account-menu > summary"' in html
        assert "rounded-full max-sm:hidden" in html.split('id="mentions"', 1)[1]


@pytest.mark.integration
@pytest.mark.django_db
class TestOpeningThePanel:
    def test_opening_clears_the_count(self, client: Client, scene: Scene) -> None:
        entry = scene.mention_me()
        client.force_login(scene.me)

        response = client.post("/mentions/seen/", {"until": entry}, headers=HTMX)

        assert response.status_code == 200
        html = response.content.decode()
        assert '<span class="sr-only">Mentions</span>' in button(html)
        assert 'hx-swap-oob="true"' in button(html)
        assert re.search(
            r'<b id="mentions-new-avatar" hx-swap-oob="true" class="[^"]* hidden"', html
        )
        assert re.search(
            r'<span id="mentions-new-menu" hx-swap-oob="true" class="[^"]* hidden">', html
        )
        board = client.get(board_page(scene.sales)).content.decode()
        assert "data-mentions-new" not in board

    def test_a_mention_after_opening_counts_again(self, client: Client, scene: Scene) -> None:
        client.force_login(scene.me)
        client.post("/mentions/seen/", {"until": scene.mention_me("one")}, headers=HTMX)

        scene.mention_me("two")

        html = client.get(board_page(scene.sales)).content.decode()
        assert '<span class="sr-only">Mentions, 1 new</span>' in button(html)

    def test_a_bad_until_is_refused(self, client: Client, scene: Scene) -> None:
        client.force_login(scene.me)

        response = client.post("/mentions/seen/", {"until": "x"}, headers=HTMX)

        assert response.status_code == 400

    def test_only_post(self, client: Client, scene: Scene) -> None:
        client.force_login(scene.me)

        assert client.get("/mentions/seen/").status_code == 405
