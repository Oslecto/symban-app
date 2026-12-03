"""K403.1: the "Boards" area. One row per board the person opens, with its
visibility, team, people and why they open it; tabs, search and filters in
the query string; Open and the ⋯ menu; Archive back to the area."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from apps.boards._access_helpers import Team, squad, team
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.models import Board
from apps.boards.usecases import create_board, set_board_visibility, update_board
from apps.workspaces.factories import a_person
from core.last_board import LAST_BOARD_SESSION_KEY

MANAGE = reverse("boards:manage")
PRIVATE, TEAM = BoardVisibility.PRIVATE, BoardVisibility.TEAM


def _as(person_id: int) -> Client:
    client = Client()
    client.force_login(User.objects.get(pk=person_id))
    return client


def _board(t: Team, name: str, visibility: BoardVisibility = BoardVisibility.WORKSPACE) -> int:
    data = BoardData(name=name, visibility=visibility)
    return create_board.execute(t.workspace_id, data, actor=t.as_(t.creator)).id


def _page(client: Client, query: str = "") -> str:
    response = client.get(MANAGE + query)
    assert response.status_code == 200
    return response.content.decode()


def _rows(html: str) -> list[str]:
    """Each row's words, tags dropped and whitespace collapsed."""
    found = re.findall(r'<li data-board-row="\d+".*?</li>', html, flags=re.S)
    return [" ".join(re.sub(r'<(?:[^>"]|"[^"]*")*>', " ", row).split()) for row in found]


def _names(html: str) -> list[str]:
    return [row.split(" Visibility:")[0] for row in _rows(html)]


@pytest.mark.integration
@pytest.mark.django_db
class TestRows:
    def test_a_row_says_who_opens_the_board_and_why_you_do(self) -> None:
        t = team()

        (row,) = _rows(_page(_as(t.member)))

        assert row.startswith(
            "Plans Visibility: Workspace Team: — none People: Everyone · 3 Your access: Workspace"
        )

    def test_a_member_sees_only_the_boards_they_open_nor_counts_the_others(self) -> None:
        t = team()
        _board(t, "Secret", PRIVATE)
        old = _board(t, "Hidden old", PRIVATE)
        update_board.execute(t.workspace_id, old, archived=True, actor=a_person())

        html = _page(_as(t.member))

        assert _names(html) == ["Plans"]
        assert "Secret" not in html and "Hidden old" not in html
        assert re.search(r'Archived <span class="ai-count">0</span>', html)

    def test_the_owner_sees_a_private_board_as_owner_access_and_manages_it(self) -> None:
        t = team()
        _board(t, "Secret", PRIVATE)

        rows = _rows(_page(_as(t.owner)))

        assert "Plans" in rows[0] and "Secret" in rows[1]
        assert "Your access: Owner access" in rows[1]
        assert "Manage access" in rows[1]

    def test_the_leader_of_its_team_sees_a_private_board_as_leader_access(self) -> None:
        t = team(PRIVATE)
        growth = squad(t)
        set_board_visibility.execute(
            t.workspace_id, t.board_id, PRIVATE, actor=t.as_(t.owner), team_id=growth.team_id
        )

        (row,) = _rows(_page(_as(growth.leader)))

        assert "Visibility: Private Team: Growth People: 2 people" in row
        assert "Your access: Leader access" in row and "Manage access" in row

    def test_who_does_not_manage_a_board_sees_its_access(self) -> None:
        t = team()

        (row,) = _rows(_page(_as(t.member)))

        assert "See access" in row and "Manage access" not in row

    def test_the_row_and_its_menu_lead_to_the_board_s_settings_access_and_playbook(
        self,
    ) -> None:
        t = team()

        html = _page(_as(t.member))

        for route in ("boards:settings", "boards:access", "playbooks:read"):
            assert f'href="{reverse(route, kwargs={"board_id": t.board_id})}"' in html
        assert f'action="{reverse("boards:archive", kwargs={"board_id": t.board_id})}"' in html

    def test_the_board_open_in_this_browser_comes_first_as_current(self) -> None:
        t = team()
        _board(t, "Alpha")
        client = _as(t.member)
        session = client.session
        session[LAST_BOARD_SESSION_KEY] = t.board_id
        session.save()

        rows = _rows(_page(client))

        assert [row.split(" ")[0] for row in rows] == ["Plans", "Alpha"]
        assert rows[0].startswith("Plans Current") and "Current" not in rows[1]


@pytest.mark.integration
@pytest.mark.django_db
class TestTabsAndFilters:
    def test_the_archived_tab_lists_the_archived_with_restore(self) -> None:
        t = team()
        old = _board(t, "Old")
        update_board.execute(t.workspace_id, old, archived=True, actor=a_person())

        html = _page(_as(t.member), "?tab=archived")

        assert _names(html) == ["Old"]
        restore = html[
            html.index(f'action="{reverse("boards:unarchive", kwargs={"board_id": old})}"') :
        ]
        # K403.2: Restore comes back to this tab.
        assert '<input type="hidden" name="from" value="manage">' in restore[:400]
        assert re.search(r'Active <span class="ai-count">1</span>', html)

    def test_searches_by_name(self) -> None:
        t = team()
        _board(t, "Landings")

        assert _names(_page(_as(t.member), "?q=land")) == ["Landings"]

    def test_filters_by_visibility_and_team(self) -> None:
        t = team(PRIVATE)
        growth = squad(t)
        set_board_visibility.execute(
            t.workspace_id, t.board_id, TEAM, actor=t.as_(t.owner), team_id=growth.team_id
        )
        _board(t, "Everyone")
        owner = _as(t.owner)

        assert _names(_page(owner, "?visibility=team")) == ["Plans"]
        assert _names(_page(owner, f"?team={growth.team_id}")) == ["Plans"]
        assert _names(_page(owner, "?visibility=workspace")) == ["Everyone"]
        assert f'<option value="{growth.team_id}"' in _page(owner)

    def test_an_unknown_filter_value_filters_nothing(self) -> None:
        t = team()

        assert _names(_page(_as(t.member), "?visibility=secret&team=²")) == ["Plans"]

    def test_says_when_nothing_matches_and_how_to_clear(self) -> None:
        t = team()

        html = _page(_as(t.member), "?q=zzz")

        assert "No boards match." in html and f'href="{MANAGE}"' in html


@pytest.mark.integration
@pytest.mark.django_db
def test_the_archive_dialogs_open_without_invoker_commands_too() -> None:
    # K403.2: boards/manage.js, like agents.js, for older browsers.
    assert "boards/manage.js" in _page(_as(team().member))


@pytest.mark.integration
@pytest.mark.django_db
class TestArchive:
    def test_archiving_from_the_area_goes_back_to_it(self) -> None:
        t = team()
        other = _board(t, "Other")

        response = _as(t.member).post(
            reverse("boards:archive", kwargs={"board_id": other}), {"from": "manage"}, follow=True
        )

        assert response.redirect_chain == [(MANAGE, 302)]
        assert "Archived Other. Restore it from Archived." in response.content.decode()
        assert Board.objects.get(pk=other).archived_at is not None

    def test_the_last_active_board_is_refused_back_in_the_area(self) -> None:
        t = team()

        response = _as(t.member).post(
            reverse("boards:archive", kwargs={"board_id": t.board_id}),
            {"from": "manage"},
            follow=True,
        )

        assert response.redirect_chain == [(MANAGE, 302)]
        assert 'role="alert"' in response.content.decode()
        assert Board.objects.get(pk=t.board_id).archived_at is None
