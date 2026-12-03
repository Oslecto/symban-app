from datetime import UTC, datetime
from itertools import product

import pytest

from apps.boards.domain.access import BoardVisibility, TeamChoice, can_access
from apps.boards.domain.board_rows import (
    BoardFilter,
    BoardRow,
    YourAccess,
    manage_page,
    people_count,
    your_access,
)


def _row(
    pk: int,
    name: str,
    *,
    visibility: BoardVisibility = BoardVisibility.WORKSPACE,
    team: TeamChoice | None = None,
    archived: bool = False,
) -> BoardRow:
    return BoardRow(
        id=pk,
        name=name,
        archived_at=datetime(2026, 11, 1, tzinfo=UTC) if archived else None,
        visibility=visibility,
        team=team,
        people_count=1,
        your_access=YourAccess.WORKSPACE,
        can_manage=False,
    )


GROWTH = TeamChoice(id=7, name="Growth")
DEV = TeamChoice(id=3, name="Dev")


@pytest.mark.unit
class TestYourAccess:
    def test_a_workspace_board_is_opened_as_anyone_of_the_workspace(self) -> None:
        reason = your_access(
            BoardVisibility.WORKSPACE, is_owner=True, is_member=True, in_team=False, is_leader=False
        )

        assert reason is YourAccess.WORKSPACE

    def test_being_added_comes_before_the_team(self) -> None:
        reason = your_access(
            BoardVisibility.TEAM, is_owner=False, is_member=True, in_team=True, is_leader=False
        )

        assert reason is YourAccess.ADDED

    def test_a_team_board_opens_to_its_team_member(self) -> None:
        reason = your_access(
            BoardVisibility.TEAM, is_owner=True, is_member=False, in_team=True, is_leader=True
        )

        assert reason is YourAccess.TEAM_MEMBER

    def test_a_private_board_of_the_team_is_leader_access(self) -> None:
        reason = your_access(
            BoardVisibility.PRIVATE, is_owner=True, is_member=False, in_team=True, is_leader=True
        )

        assert reason is YourAccess.LEADER

    def test_what_only_the_owner_role_opens_is_owner_access(self) -> None:
        reason = your_access(
            BoardVisibility.PRIVATE, is_owner=True, is_member=False, in_team=True, is_leader=False
        )

        assert reason is YourAccess.OWNER

    def test_a_board_no_person_rule_opens_is_the_agent_token_s_own(self) -> None:
        reason = your_access(
            BoardVisibility.PRIVATE, is_owner=False, is_member=False, in_team=False, is_leader=False
        )

        assert reason is YourAccess.AGENT

    def test_a_person_gets_a_person_reason_exactly_when_can_access_opens_it(self) -> None:
        # The same rule as can_access: AGENT only where it says closed.
        flags = product((False, True), repeat=4)
        for visibility, (owner, member, team, leader) in product(BoardVisibility, flags):
            reason = your_access(
                visibility, is_owner=owner, is_member=member, in_team=team, is_leader=leader
            )
            opens = can_access(
                visibility, is_owner=owner, is_member=member, in_team=team, is_leader=leader
            )

            assert (reason is not YourAccess.AGENT) == opens


@pytest.mark.unit
class TestPeopleCount:
    def test_a_workspace_board_counts_everyone(self) -> None:
        count = people_count(
            BoardVisibility.WORKSPACE,
            everyone={1, 2, 3},
            member_ids=set(),
            team_members=frozenset(),
            team_leaders=frozenset(),
        )

        assert count == 3

    def test_a_team_board_counts_its_members_and_its_team_once(self) -> None:
        count = people_count(
            BoardVisibility.TEAM,
            everyone={1, 2, 3, 4},
            member_ids={1, 2},
            team_members=frozenset({2, 3}),
            team_leaders=frozenset({3}),
        )

        assert count == 3

    def test_a_private_board_counts_its_members_and_its_team_s_leaders_only(self) -> None:
        count = people_count(
            BoardVisibility.PRIVATE,
            everyone={1, 2, 3, 4},
            member_ids={1},
            team_members=frozenset({2, 3}),
            team_leaders=frozenset({3}),
        )

        assert count == 2

    def test_who_left_the_workspace_is_not_counted(self) -> None:
        count = people_count(
            BoardVisibility.PRIVATE,
            everyone={1},
            member_ids={1, 9},
            team_members=frozenset(),
            team_leaders=frozenset(),
        )

        assert count == 1


@pytest.mark.unit
class TestManagePage:
    def test_counts_both_tabs_and_shows_the_active_by_default(self) -> None:
        rows = [_row(1, "Alpha"), _row(2, "Old", archived=True), _row(3, "Beta")]

        page = manage_page(rows, BoardFilter(), current_id=None)

        assert [row.id for row in page.rows] == [1, 3]
        assert (page.active_count, page.archived_count) == (2, 1)

    def test_the_archived_tab_lists_only_the_archived(self) -> None:
        rows = [_row(1, "Alpha"), _row(2, "Old", archived=True)]

        page = manage_page(rows, BoardFilter(archived=True), current_id=None)

        assert [row.id for row in page.rows] == [2]

    def test_the_current_board_comes_first_and_the_rest_keep_their_order(self) -> None:
        rows = [_row(1, "Alpha"), _row(2, "Beta"), _row(3, "Gamma")]

        page = manage_page(rows, BoardFilter(), current_id=2)

        assert [row.id for row in page.rows] == [2, 1, 3]
        assert page.current_id == 2

    def test_an_archived_current_board_is_not_current(self) -> None:
        rows = [_row(1, "Alpha"), _row(2, "Old", archived=True)]

        page = manage_page(rows, BoardFilter(archived=True), current_id=2)

        assert page.current_id is None

    def test_searches_the_name_ignoring_case(self) -> None:
        rows = [_row(1, "Landings Q1"), _row(2, "Dev")]

        page = manage_page(rows, BoardFilter(q="LAND"), current_id=None)

        assert [row.id for row in page.rows] == [1]

    def test_filters_by_visibility_and_team_together(self) -> None:
        rows = [
            _row(1, "A", visibility=BoardVisibility.TEAM, team=GROWTH),
            _row(2, "B", visibility=BoardVisibility.PRIVATE, team=GROWTH),
            _row(3, "C", visibility=BoardVisibility.TEAM, team=DEV),
        ]

        page = manage_page(
            rows, BoardFilter(visibility=BoardVisibility.TEAM, team_id=7), current_id=None
        )

        assert [row.id for row in page.rows] == [1]

    def test_offers_the_teams_of_the_listed_boards_by_name_once(self) -> None:
        rows = [
            _row(1, "A", visibility=BoardVisibility.TEAM, team=GROWTH),
            _row(2, "B", visibility=BoardVisibility.PRIVATE, team=GROWTH),
            _row(3, "C", visibility=BoardVisibility.TEAM, team=DEV, archived=True),
            _row(4, "D"),
        ]

        page = manage_page(rows, BoardFilter(), current_id=None)

        assert page.teams == (DEV, GROWTH)

    def test_says_whether_a_filter_narrows_the_list(self) -> None:
        rows = [_row(1, "A")]

        assert manage_page(rows, BoardFilter(), current_id=None).filtering is False
        assert manage_page(rows, BoardFilter(archived=True), current_id=None).filtering is False
        assert manage_page(rows, BoardFilter(q="x"), current_id=None).filtering is True
        assert manage_page(rows, BoardFilter(team_id=1), current_id=None).filtering is True
        visibility = BoardFilter(visibility=BoardVisibility.PRIVATE)
        assert manage_page(rows, visibility, current_id=None).filtering is True


@pytest.mark.unit
def test_a_row_is_archived_when_it_has_an_archive_date() -> None:
    assert _row(1, "A", archived=True).archived is True
    assert _row(1, "A").archived is False
