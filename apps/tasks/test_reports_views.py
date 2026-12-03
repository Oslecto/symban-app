import re
from datetime import timedelta
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.gateways import board_access_gateway, column_gateway
from apps.boards.usecases import create_board
from apps.tasks._activity_helpers import rewrite_time
from apps.tasks.domain.entities import TaskData
from apps.tasks.gateways import activity_gateway
from apps.tasks.usecases import create_task, get_task, move_task
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    WorkspaceFactory,
)
from apps.workspaces.gateways import membership_gateway

REPORTS = reverse("tasks:reports")
MENU_LINK = f'href="{REPORTS}"'


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _people(role: Role = Role.OWNER) -> tuple[int, User]:
    workspace_id = WorkspaceFactory.create().pk
    user = MembershipFactory.create(
        workspace_id=workspace_id, role=role, user__first_name="Olga"
    ).user
    return workspace_id, user


def _deliver(workspace_id: int, board_id: int, by: User) -> None:
    todo, _, done = column_gateway.list_columns(board_id)
    actor = Actor.person(by.pk)
    task = create_task.execute(workspace_id, todo.pk, TaskData(title="Ship"), actor=actor)
    move_task.execute(workspace_id, task.pk, done.pk, actor=actor)


def _total(html: str, name: str) -> str:
    match = re.search(rf'data-total="{name}">(\d+)<', html)
    assert match is not None, name
    return match.group(1)


@pytest.mark.integration
@pytest.mark.django_db
class TestReportsPage:
    def test_an_owner_sees_the_numbers_by_person(self) -> None:
        workspace_id, owner = _people()
        board = create_board.execute(workspace_id, BoardData(name="Plans"))
        _deliver(workspace_id, board.pk, owner)

        response = _client(owner).get(REPORTS)

        html = response.content.decode()
        assert response.status_code == 200
        assert [_total(html, n) for n in ("delivered", "worked", "in_progress", "waiting")] == [
            "1",
            "1",
            "0",
            "0",
        ]
        assert "last 7 days · 1 created" in html
        assert f'data-person="person:{owner.pk}"' in html
        # The person's line per board links to the board.
        assert f'<a href="/b/{board.pk}-plans/"' in html
        assert "<span>Plans</span></a>" in html
        assert '<a href="?days=7&amp;view=people" aria-current="page"' in html
        assert 'aria-label="Delivered per day over 7 days: 1 in all, at most 1 in a day"' in html

    def test_a_private_board_has_its_lock_by_person_too(self) -> None:
        workspace_id, owner = _people()
        board = create_board.execute(
            workspace_id, BoardData(name="Plans", visibility=BoardVisibility.PRIVATE)
        )
        _deliver(workspace_id, board.pk, owner)

        html = _client(owner).get(REPORTS).content.decode()

        assert 'aria-label="Private board"' in html

    def test_by_board_with_a_link_to_each_board(self) -> None:
        workspace_id, owner = _people()
        board = create_board.execute(
            workspace_id, BoardData(name="Plans", visibility=BoardVisibility.PRIVATE)
        )

        html = _client(owner).get(REPORTS + "?view=boards&days=30").content.decode()

        assert f'data-board="{board.pk}"' in html
        assert f'href="/b/{board.pk}-plans/"' in html
        assert 'aria-label="Private board"' in html
        assert '<a href="?days=30&amp;view=boards" aria-current="page"' in html
        assert "last 30 days" in html

    @pytest.mark.parametrize("query", ["?days=14", "?view=cards", "?days=x&view=boards"])
    def test_a_query_it_does_not_take_reads_as_the_defaults(self, query: str) -> None:
        _, owner = _people()

        html = _client(owner).get(REPORTS + query).content.decode()

        assert '<a href="?days=7&amp;view=people" aria-current="page"' in html

    def test_nobody_worked_yet(self) -> None:
        _, owner = _people()

        html = _client(owner).get(REPORTS).content.decode()

        assert "Nobody delivered or moved a card in the last 7 days." in html

    def test_a_member_sees_the_boards_they_open_and_only_their_own_row(self) -> None:
        """K410: the boards' whole numbers, but by person their own row."""
        workspace_id, member = _people(Role.MEMBER)
        colleague = MembershipFactory.create(
            workspace_id=workspace_id, role=Role.OWNER, user__first_name="Zeca"
        ).user
        plans = create_board.execute(workspace_id, BoardData(name="Plans"))
        secret = create_board.execute(
            workspace_id, BoardData(name="Secret", visibility=BoardVisibility.PRIVATE)
        )
        _deliver(workspace_id, plans.pk, member)
        _deliver(workspace_id, plans.pk, colleague)
        client = _client(member)

        people = client.get(REPORTS).content.decode()
        boards = client.get(REPORTS + "?view=boards").content.decode()

        assert "1 board · the boards you open, your own numbers by person" in people
        assert _total(people, "delivered") == "2"
        assert f'data-person="person:{member.pk}"' in people
        assert f'data-person="person:{colleague.pk}"' not in people
        assert "Zeca" not in people
        assert f'data-board="{plans.pk}"' in boards
        assert f'data-board="{secret.pk}"' not in boards

    def test_a_member_who_did_nothing_is_told_so(self) -> None:
        _, member = _people(Role.MEMBER)

        html = _client(member).get(REPORTS).content.decode()

        assert "You did not deliver or move a card in the last 7 days." in html

    def test_who_left_the_workspace_meanwhile_gets_403_with_why(self) -> None:
        """K410: the page's request passed the workspace check, then the
        person was removed before the report read their role. Real
        gateway, real removal; the patch only places it in that gap."""
        _, member = _people(Role.MEMBER)
        membership_id = member.membership.pk
        real = membership_gateway.role_and_leadership

        def removed_first(user_id: int, workspace_id: int | None = None) -> object:
            if workspace_id is not None:
                membership_gateway.remove(membership_id)
            return real(user_id, workspace_id)

        with mock.patch.object(membership_gateway, "role_and_leadership", removed_first):
            response = _client(member).get(REPORTS)

        assert response.status_code == 403
        assert "tasks/reports_forbidden.html" in [t.name for t in response.templates]
        assert "Reports are for the workspace&#x27;s people." in response.content.decode()

    def test_reading_only(self) -> None:
        _, owner = _people()

        assert _client(owner).post(REPORTS).status_code == 405


@pytest.mark.integration
@pytest.mark.django_db
class TestTeamLeader:
    def _leader(self) -> tuple[User, int, int]:
        """A Member who leads Growth, with a Growth board and a Dev one."""
        workspace_id, leader = _people(Role.MEMBER)
        growth, dev = TeamFactory.create_batch(2, workspace_id=workspace_id)
        TeamMemberFactory.create(team=growth, person=leader, is_leader=True)
        boards = []
        for name, team in (("Growth", growth), ("Dev", dev)):
            board = create_board.execute(workspace_id, BoardData(name=name))
            board_access_gateway.set_access(board.pk, BoardVisibility.TEAM, team.pk)
            boards.append(board.pk)
        return leader, boards[0], boards[1]

    def test_reports_on_the_boards_of_their_teams(self) -> None:
        leader, growth, dev = self._leader()

        response = _client(leader).get(REPORTS + "?view=boards")

        html = response.content.decode()
        assert response.status_code == 200
        assert "1 board · the boards you open, everyone's numbers on your teams' boards" in (
            html.replace("&#x27;", "'")
        )
        assert f'data-board="{growth}"' in html
        assert f'data-board="{dev}"' not in html

    def test_by_column_offers_and_shows_only_their_teams_boards(self) -> None:
        """K407.2: the board picker lists the scope; another team's board
        reads as one that does not exist."""
        leader, growth, dev = self._leader()
        client = _client(leader)

        html = client.get(REPORTS + "?view=columns").content.decode()
        refused = client.get(REPORTS + f"?view=columns&board={dev}")

        assert f'<option value="{growth}" selected>Growth</option>' in html
        assert f'value="{dev}"' not in html
        assert refused.status_code == 404
        assert "Dev" not in refused.content.decode()

    def test_on_a_board_they_open_as_a_member_only_their_own_row(self) -> None:
        """K415: in Dev without leading it, the leader gets Dev's whole
        numbers, a Dev colleague's row only for Growth, their own row for
        both."""
        leader, growth, dev = self._leader()
        workspace_id = leader.membership.workspace_id
        colleague = MembershipFactory.create(
            workspace_id=workspace_id, role=Role.MEMBER, user__first_name="Zeca"
        ).user
        for board_id in (growth, dev):
            board_access_gateway.add_member(board_id, colleague.pk)
        board_access_gateway.add_member(dev, leader.pk)
        _deliver(workspace_id, dev, colleague)
        _deliver(workspace_id, dev, leader)
        _deliver(workspace_id, growth, colleague)
        client = _client(leader)

        people = client.get(REPORTS).content.decode()
        boards = client.get(REPORTS + "?view=boards").content.decode()

        assert _total(people, "delivered") == "3"
        assert f'data-board="{dev}"' in boards
        rows = re.findall(r'data-person="person:(\d+)"', people)
        assert sorted(int(row) for row in rows) == sorted([leader.pk, colleague.pk])
        # Zeca's row counts Growth only: one delivered, one board line.
        zeca = people.split(f'data-person="person:{colleague.pk}"')[1].split("data-person=")[0]
        assert "<span>Growth</span>" in zeca
        assert "<span>Dev</span>" not in zeca

    def test_has_reports_in_the_menu(self) -> None:
        leader, _, _ = self._leader()

        html = _client(leader).get(reverse("workspaces:members")).content.decode()

        assert MENU_LINK in html


@pytest.mark.integration
@pytest.mark.django_db
class TestMenuItem:
    def test_an_owner_has_reports_in_the_menu(self) -> None:
        _, owner = _people()

        html = _client(owner).get(reverse("workspaces:members")).content.decode()

        assert MENU_LINK in html

    def test_marked_while_on_it(self) -> None:
        _, owner = _people()

        html = _client(owner).get(REPORTS).content.decode()

        assert f'{MENU_LINK} aria-current="page"' in html

    def test_a_member_has_reports_in_the_menu(self) -> None:
        _, member = _people(Role.MEMBER)

        html = _client(member).get(reverse("workspaces:members")).content.decode()

        assert MENU_LINK in html


def _flow(workspace_id: int, board_id: int, by: User, cards: int) -> list[int]:
    """`cards` cards through To do (a day), Doing (4 h) and into Done, the
    last move 6 hours ago; and one card in Doing for 30 hours. Returns
    the ids, the one still in Doing last."""
    todo, doing, done = column_gateway.list_columns(board_id)
    actor = Actor.person(by.pk)
    now = timezone.now()
    ids = []
    for _ in range(cards):
        task = create_task.execute(workspace_id, todo.pk, TaskData(title="Ship"), actor=actor)
        move_task.execute(workspace_id, task.pk, doing.pk, actor=actor)
        move_task.execute(workspace_id, task.pk, done.pk, actor=actor)
        for entry, hours in zip(
            activity_gateway.list_newest(task.pk, 10), (34, 10, 6), strict=True
        ):
            rewrite_time(entry.pk, now - timedelta(hours=hours))
        ids.append(task.pk)
    stuck = create_task.execute(workspace_id, todo.pk, TaskData(title="Stuck"), actor=actor)
    move_task.execute(workspace_id, stuck.pk, doing.pk, actor=actor)
    for entry, hours in zip(activity_gateway.list_newest(stuck.pk, 10), (40, 30), strict=True):
        rewrite_time(entry.pk, now - timedelta(hours=hours))
    return [*ids, stuck.pk]


def _row(html: str, column_id: int) -> str:
    match = re.search(rf'<li [^>]*data-column="{column_id}">(.*?)</li>', html, re.S)
    assert match is not None, column_id
    return match.group(1)


@pytest.mark.integration
@pytest.mark.django_db
class TestByColumn:
    """K407.2: one board's time in each column (spec: K407 comment 22816)."""

    def test_the_slowest_column_its_numbers_and_what_is_in_it_now(self) -> None:
        workspace_id, owner = _people()
        board = create_board.execute(workspace_id, BoardData(name="Plans"))
        todo, doing, done = column_gateway.list_columns(board.pk)
        stuck = _flow(workspace_id, board.pk, owner, cards=5)[-1]

        url = REPORTS + f"?view=columns&board={board.pk}&days=30"
        html = _client(owner).get(url).content.decode()

        assert (
            "Slowest column: Doing</strong>. Cards stay there 4 h (median), and 1 in 10 stays"
            " more than 4 h. 1 card is there now." in html
        )
        row = _row(html, doing.pk)
        assert "Bottleneck</span>" in row
        assert '<b class="font-semibold text-text" data-stat="median">4 h</b>' in row
        assert '<span data-stat="passages">5</span>' in row
        assert "Over p90</span>" in row
        key = get_task.execute(workspace_id, stuck).key
        assert f'href="/b/{board.pk}-plans/t/{stuck}-{key.lower()}/"' in row
        assert f">{key}</a> 30 h" in row
        assert "Entry queue, not ranked" in _row(html, todo.pk)
        assert '<b class="font-semibold text-text" data-stat="median">24 h</b>' in _row(
            html, todo.pk
        )
        last = _row(html, done.pk)
        assert "Delivered, no time kept" in last
        assert '<b class="font-semibold text-text">5</b> now</span>' in last
        assert '<a href="?days=30&amp;view=columns" aria-current="page"' in html
        assert f'<a href="?days=7&amp;view=columns&amp;board={board.pk}"' in html

    def test_under_five_passages_there_is_no_bottleneck(self) -> None:
        workspace_id, owner = _people()
        board = create_board.execute(workspace_id, BoardData(name="Plans"))
        _, doing, _ = column_gateway.list_columns(board.pk)
        _flow(workspace_id, board.pk, owner, cards=4)

        html = _client(owner).get(REPORTS + f"?view=columns&board={board.pk}").content.decode()

        assert "No bottleneck yet: no middle column has 5 passages in the last 7 days." in html
        assert "Not enough data" in _row(html, doing.pk)
        assert "Bottleneck</span>" not in html

    def test_without_a_board_the_first_of_the_scope(self) -> None:
        workspace_id, owner = _people()
        create_board.execute(workspace_id, BoardData(name="Zeta"))
        alpha = create_board.execute(workspace_id, BoardData(name="Alpha"))

        html = _client(owner).get(REPORTS + "?view=columns").content.decode()

        assert f'<option value="{alpha.pk}" selected>Alpha</option>' in html
        assert "Columns of Alpha" in html
        assert "No bottleneck yet" in html

    def test_no_board_yet(self) -> None:
        _, owner = _people()

        html = _client(owner).get(REPORTS + "?view=columns").content.decode()

        assert "No boards yet." in html

    @pytest.mark.parametrize("board", ["999999", "abc", "0"])
    def test_a_board_that_does_not_exist(self, board: str) -> None:
        _, owner = _people()

        response = _client(owner).get(REPORTS + f"?view=columns&board={board}")

        # An id that is not one reads as the defaults, as any query it does not take.
        assert response.status_code == (404 if board == "999999" else 200)

    def test_another_workspaces_board_is_not_found(self) -> None:
        _, owner = _people()
        other_workspace, _ = _people()
        theirs = create_board.execute(other_workspace, BoardData(name="Theirs"))

        response = _client(owner).get(REPORTS + f"?view=columns&board={theirs.pk}")

        assert response.status_code == 404
        assert "Theirs" not in response.content.decode()

    def test_the_other_views_do_not_show_it(self) -> None:
        workspace_id, owner = _people()
        create_board.execute(workspace_id, BoardData(name="Plans"))

        html = _client(owner).get(REPORTS + "?view=boards").content.decode()

        assert "data-verdict" not in html
        assert '<a href="?days=7&amp;view=columns"' in html
