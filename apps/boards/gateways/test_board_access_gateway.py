import itertools

import pytest
from django.db import connection

from apps.boards.domain.access import BoardVisibility, can_access
from apps.boards.factories import BoardFactory
from apps.boards.gateways import board_access_gateway
from apps.boards.models import Board, BoardMember
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    UserFactory,
    WorkspaceFactory,
)
from apps.workspaces.models import Team


def _board(workspace_id: int, visibility: BoardVisibility, team: Team | None = None) -> Board:
    return BoardFactory.create(workspace_id=workspace_id, visibility=visibility, team=team)


def _team(workspace_id: int) -> Team:
    return TeamFactory.create(workspace_id=workspace_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestAddMember:
    def test_records_the_person_on_the_board(self) -> None:
        board = BoardFactory.create()
        person = UserFactory.create()

        board_access_gateway.add_member(board.id, person.id)

        assert list(BoardMember.objects.values_list("board_id", "person_id")) == [
            (board.id, person.id)
        ]

    def test_idempotent_adding_twice_keeps_one_row(self) -> None:
        board = BoardFactory.create()
        person = UserFactory.create()

        first = board_access_gateway.add_member(board.id, person.id)
        second = board_access_gateway.add_member(board.id, person.id)

        assert BoardMember.objects.filter(board=board, person=person).count() == 1
        assert (first, second) == (True, False)


@pytest.mark.integration
@pytest.mark.django_db
class TestMembers:
    def test_removes_a_member_once(self) -> None:
        board = BoardFactory.create()
        person = UserFactory.create()
        board_access_gateway.add_member(board.id, person.id)

        first = board_access_gateway.remove_member(board.id, person.id)
        second = board_access_gateway.remove_member(board.id, person.id)

        assert (first, second) == (True, False)
        assert not BoardMember.objects.exists()

    def test_lists_the_member_ids_of_one_board(self) -> None:
        board, other = BoardFactory.create(), BoardFactory.create()
        ana, bia = UserFactory.create(), UserFactory.create()
        for person in (bia, ana):
            board_access_gateway.add_member(board.id, person.id)
        board_access_gateway.add_member(other.id, ana.id)

        assert board_access_gateway.member_ids(board.id) == sorted([ana.id, bia.id])

    def test_lists_the_boards_a_person_is_a_member_of(self) -> None:
        board, other = BoardFactory.create(), BoardFactory.create()
        person = UserFactory.create()
        board_access_gateway.add_member(board.id, person.id)

        assert board_access_gateway.member_board_ids(person.id) == {board.id}
        assert other.id not in board_access_gateway.member_board_ids(person.id)

    def test_tells_a_workspace_owner(self) -> None:
        workspace = WorkspaceFactory.create()
        owner, member = _person(workspace.id, Role.OWNER), _person(workspace.id, Role.MEMBER)

        assert board_access_gateway.is_owner(workspace.id, owner) is True
        assert board_access_gateway.is_owner(workspace.id, member) is False
        assert board_access_gateway.is_owner(WorkspaceFactory.create().id, owner) is False

    def test_sets_the_visibility_once(self) -> None:
        board = BoardFactory.create()

        first = board_access_gateway.set_access(board.id, BoardVisibility.PRIVATE, None)
        second = board_access_gateway.set_access(board.id, BoardVisibility.PRIVATE, None)

        board.refresh_from_db()
        assert (first, second, board.visibility) == (True, False, BoardVisibility.PRIVATE)

    def test_sets_the_team_with_the_visibility(self) -> None:
        # K398.4: the team alone is a change too, and a workspace board
        # drops it in the same UPDATE (board_team_matches_visibility).
        board = BoardFactory.create()
        team = _team(board.workspace_id)

        steps = [
            board_access_gateway.set_access(board.id, BoardVisibility.TEAM, team.pk),
            board_access_gateway.set_access(board.id, BoardVisibility.PRIVATE, team.pk),
            board_access_gateway.set_access(board.id, BoardVisibility.PRIVATE, None),
            board_access_gateway.set_access(board.id, BoardVisibility.PRIVATE, None),
        ]
        board_access_gateway.set_access(board.id, BoardVisibility.PRIVATE, team.pk)
        last = board_access_gateway.set_access(board.id, BoardVisibility.WORKSPACE, None)

        board.refresh_from_db()
        assert (steps, last) == ([True, True, True, False], True)
        assert (board.visibility, board.team_id) == (BoardVisibility.WORKSPACE, None)


def _person(workspace_id: int, role: Role) -> int:
    return MembershipFactory.create(workspace_id=workspace_id, role=role).user_id


@pytest.mark.integration
@pytest.mark.django_db
class TestMemberIdsByBoard:
    def test_groups_the_members_of_the_boards_asked_for(self) -> None:
        one, two, other = BoardFactory.create(), BoardFactory.create(), BoardFactory.create()
        ana, bia = UserFactory.create(), UserFactory.create()
        for board, person in [(one, ana), (one, bia), (two, bia), (other, ana)]:
            board_access_gateway.add_member(board.id, person.id)
        empty = BoardFactory.create()

        members = board_access_gateway.member_ids_by_board([one.id, two.id, empty.id])

        assert members == {one.id: {ana.id, bia.id}, two.id: {bia.id}}


@pytest.mark.integration
@pytest.mark.django_db
class TestAccessibleBoardIds:
    def test_a_member_sees_workspace_boards_and_the_private_ones_they_belong_to(self) -> None:
        workspace = WorkspaceFactory.create()
        person = _person(workspace.id, Role.MEMBER)
        open_board = _board(workspace.id, BoardVisibility.WORKSPACE)
        mine = _board(workspace.id, BoardVisibility.PRIVATE)
        _board(workspace.id, BoardVisibility.PRIVATE)
        board_access_gateway.add_member(mine.id, person)

        ids = board_access_gateway.accessible_board_ids(workspace.id, person)

        assert ids == {open_board.id, mine.id}

    def test_an_owner_sees_every_board_of_the_workspace(self) -> None:
        workspace = WorkspaceFactory.create()
        open_board = _board(workspace.id, BoardVisibility.WORKSPACE)
        private = _board(workspace.id, BoardVisibility.PRIVATE)

        ids = board_access_gateway.accessible_board_ids(
            workspace.id, _person(workspace.id, Role.OWNER)
        )

        assert ids == {open_board.id, private.id}

    def test_no_person_sees_only_workspace_boards(self) -> None:
        # A workspace credential whose person was deleted (K395, decision 6).
        workspace = WorkspaceFactory.create()
        open_board = _board(workspace.id, BoardVisibility.WORKSPACE)
        _board(workspace.id, BoardVisibility.PRIVATE)

        ids = board_access_gateway.accessible_board_ids(workspace.id, None)

        assert ids == {open_board.id}

    def test_a_person_who_left_keeps_no_private_board_through_a_stale_member_row(self) -> None:
        # K395.1 review (21304): the board member row outlives the
        # workspace membership; the membership decides.
        workspace = WorkspaceFactory.create()
        open_board = _board(workspace.id, BoardVisibility.WORKSPACE)
        private = _board(workspace.id, BoardVisibility.PRIVATE)
        person = UserFactory.create()
        board_access_gateway.add_member(private.id, person.id)

        ids = board_access_gateway.accessible_board_ids(workspace.id, person.id)

        assert ids == {open_board.id}

    def test_an_owner_of_another_workspace_sees_only_its_workspace_boards(self) -> None:
        # K395.1 review (21304): the role is read in the board's workspace,
        # never taken from the caller.
        workspace = WorkspaceFactory.create()
        open_board = _board(workspace.id, BoardVisibility.WORKSPACE)
        _board(workspace.id, BoardVisibility.PRIVATE)
        outsider = _person(WorkspaceFactory.create().id, Role.OWNER)

        ids = board_access_gateway.accessible_board_ids(workspace.id, outsider)

        assert ids == {open_board.id}

    def test_never_a_board_of_another_workspace(self) -> None:
        workspace = WorkspaceFactory.create()
        elsewhere = WorkspaceFactory.create()
        private = _board(elsewhere.id, BoardVisibility.PRIVATE)
        _board(elsewhere.id, BoardVisibility.WORKSPACE)

        for role in Role:
            person = _person(workspace.id, role)
            board_access_gateway.add_member(private.id, person)
            assert board_access_gateway.accessible_board_ids(workspace.id, person) == set()


@pytest.mark.integration
@pytest.mark.django_db
class TestTeams:
    """K398: a Team board opens to its team; a team's leaders open every
    board of the team, private ones too."""

    def test_a_leader_opens_the_private_boards_of_their_team_only(self) -> None:
        workspace = WorkspaceFactory.create()
        growth, dev = _team(workspace.id), _team(workspace.id)
        ours = _board(workspace.id, BoardVisibility.PRIVATE, growth)
        _board(workspace.id, BoardVisibility.PRIVATE, dev)
        _board(workspace.id, BoardVisibility.PRIVATE)
        leader = _person(workspace.id, Role.MEMBER)
        TeamMemberFactory.create(team=growth, person_id=leader, is_leader=True)

        assert board_access_gateway.accessible_board_ids(workspace.id, leader) == {ours.id}

    def test_a_team_member_opens_its_team_boards_but_not_its_private_ones(self) -> None:
        workspace = WorkspaceFactory.create()
        growth = _team(workspace.id)
        landings = _board(workspace.id, BoardVisibility.TEAM, growth)
        _board(workspace.id, BoardVisibility.PRIVATE, growth)
        _board(workspace.id, BoardVisibility.TEAM, _team(workspace.id))
        person = _person(workspace.id, Role.MEMBER)
        TeamMemberFactory.create(team=growth, person_id=person)

        assert board_access_gateway.accessible_board_ids(workspace.id, person) == {landings.id}

    def test_a_person_in_two_teams_opens_the_team_boards_of_both(self) -> None:
        workspace = WorkspaceFactory.create()
        growth, dev = _team(workspace.id), _team(workspace.id)
        boards = {_board(workspace.id, BoardVisibility.TEAM, team).id for team in (growth, dev)}
        person = _person(workspace.id, Role.MEMBER)
        for team in (growth, dev):
            TeamMemberFactory.create(team=team, person_id=person)

        assert board_access_gateway.accessible_board_ids(workspace.id, person) == boards

    def test_a_person_who_left_keeps_no_board_through_a_stale_team_row(self) -> None:
        # As with board members (K395.1 review): the workspace membership
        # decides, not a team row left behind.
        workspace = WorkspaceFactory.create()
        growth = _team(workspace.id)
        open_board = _board(workspace.id, BoardVisibility.WORKSPACE)
        _board(workspace.id, BoardVisibility.TEAM, growth)
        _board(workspace.id, BoardVisibility.PRIVATE, growth)
        person = UserFactory.create()
        TeamMemberFactory.create(team=growth, person=person, is_leader=True)

        ids = board_access_gateway.accessible_board_ids(workspace.id, person.id)

        assert ids == {open_board.id}


@pytest.mark.integration
@pytest.mark.django_db
class TestLedBoardIds:
    """K400.3: the leader clause alone, the boards a leader reports on."""

    def test_the_boards_of_the_teams_they_lead_and_nothing_else_they_open(self) -> None:
        workspace = WorkspaceFactory.create()
        growth, dev, ops = _team(workspace.id), _team(workspace.id), _team(workspace.id)
        led = {
            _board(workspace.id, BoardVisibility.TEAM, growth).id,
            _board(workspace.id, BoardVisibility.PRIVATE, growth).id,
            _board(workspace.id, BoardVisibility.TEAM, dev).id,
        }
        open_board = _board(workspace.id, BoardVisibility.WORKSPACE)
        added_to = _board(workspace.id, BoardVisibility.PRIVATE)
        in_team = _board(workspace.id, BoardVisibility.TEAM, ops)
        leader = _person(workspace.id, Role.MEMBER)
        for team in (growth, dev):
            TeamMemberFactory.create(team=team, person_id=leader, is_leader=True)
        TeamMemberFactory.create(team=ops, person_id=leader)
        board_access_gateway.add_member(added_to.id, leader)

        assert board_access_gateway.led_board_ids(workspace.id, leader) == led
        # The same person opens more boards than they lead.
        opened = board_access_gateway.accessible_board_ids(workspace.id, leader)
        assert opened == led | {open_board.id, added_to.id, in_team.id}

    def test_nothing_for_a_team_of_another_workspace(self) -> None:
        workspace, other = WorkspaceFactory.create(), WorkspaceFactory.create()
        theirs = _team(other.id)
        _board(other.id, BoardVisibility.TEAM, theirs)
        leader = _person(workspace.id, Role.MEMBER)
        TeamMemberFactory.create(team=theirs, person_id=leader, is_leader=True)

        assert board_access_gateway.led_board_ids(workspace.id, leader) == set()


@pytest.mark.integration
@pytest.mark.django_db
class TestApartBoardIds:
    """K398.5: what a person opens only as an Owner, and only as a leader."""

    def test_an_owner_apart_from_what_a_member_opens(self) -> None:
        workspace = WorkspaceFactory.create()
        _board(workspace.id, BoardVisibility.WORKSPACE)
        private = _board(workspace.id, BoardVisibility.PRIVATE)
        team_board = _board(workspace.id, BoardVisibility.TEAM, _team(workspace.id))
        owner = _person(workspace.id, Role.OWNER)

        apart = board_access_gateway.apart_board_ids(workspace.id, owner)

        assert apart == ({private.id, team_board.id}, set())

    def test_a_leader_apart_from_what_their_team_opens(self) -> None:
        workspace = WorkspaceFactory.create()
        growth = _team(workspace.id)
        _board(workspace.id, BoardVisibility.TEAM, growth)
        notes = _board(workspace.id, BoardVisibility.PRIVATE, growth)
        mine = _board(workspace.id, BoardVisibility.PRIVATE, growth)
        _board(workspace.id, BoardVisibility.PRIVATE)
        leader = _person(workspace.id, Role.MEMBER)
        TeamMemberFactory.create(team=growth, person_id=leader, is_leader=True)
        board_access_gateway.add_member(mine.id, leader)

        assert board_access_gateway.apart_board_ids(workspace.id, leader) == (set(), {notes.id})

    def test_an_owner_who_leads_the_team_sees_it_as_leader(self) -> None:
        workspace = WorkspaceFactory.create()
        growth = _team(workspace.id)
        notes = _board(workspace.id, BoardVisibility.PRIVATE, growth)
        owner = _person(workspace.id, Role.OWNER)
        TeamMemberFactory.create(team=growth, person_id=owner, is_leader=True)

        assert board_access_gateway.apart_board_ids(workspace.id, owner) == (set(), {notes.id})

    def test_nothing_for_someone_who_left(self) -> None:
        workspace = WorkspaceFactory.create()
        growth = _team(workspace.id)
        _board(workspace.id, BoardVisibility.PRIVATE, growth)
        person = UserFactory.create()
        TeamMemberFactory.create(team=growth, person=person, is_leader=True)

        assert board_access_gateway.apart_board_ids(workspace.id, person.pk) == (set(), set())


@pytest.mark.integration
@pytest.mark.django_db
class TestCanAccess:
    @pytest.mark.parametrize(
        ("visibility", "is_owner", "is_member", "in_team", "is_leader"),
        [
            combination
            for combination in itertools.product(
                BoardVisibility, (False, True), (False, True), (False, True), (False, True)
            )
            # A leader is in the team; a workspace board has no team.
            if (combination[3] or not combination[4])
            and (combination[0] is not BoardVisibility.WORKSPACE or not combination[3])
        ],
    )
    def test_agrees_with_the_domain_rule(
        self,
        visibility: BoardVisibility,
        is_owner: bool,
        is_member: bool,
        in_team: bool,
        is_leader: bool,
    ) -> None:
        # The SQL filter and the domain rule are the same decision: every
        # combination gives the same answer, from both functions.
        workspace = WorkspaceFactory.create()
        team = None if visibility is BoardVisibility.WORKSPACE else _team(workspace.id)
        board = _board(workspace.id, visibility, team)
        person = _person(workspace.id, Role.OWNER if is_owner else Role.MEMBER)
        if is_member:
            board_access_gateway.add_member(board.id, person)
        if in_team and team is not None:
            TeamMemberFactory.create(team=team, person_id=person, is_leader=is_leader)
        expected = can_access(
            visibility,
            is_owner=is_owner,
            is_member=is_member,
            in_team=in_team,
            is_leader=is_leader,
        )

        assert board_access_gateway.can_access(board.workspace_id, board.id, person) is expected
        listed = board.id in board_access_gateway.accessible_board_ids(board.workspace_id, person)
        assert listed is expected
        opener = person in board_access_gateway.opener_ids(board.workspace_id, board.id)
        assert opener is expected

    def test_an_unknown_board_is_not_accessible(self) -> None:
        workspace = WorkspaceFactory.create()
        owner = _person(workspace.id, Role.OWNER)

        assert board_access_gateway.can_access(workspace.id, 999_999, owner) is False

    def test_an_owner_does_not_open_a_board_of_another_workspace(self) -> None:
        workspace = WorkspaceFactory.create()
        elsewhere = _board(WorkspaceFactory.create().id, BoardVisibility.WORKSPACE)
        owner = _person(workspace.id, Role.OWNER)

        assert board_access_gateway.can_access(workspace.id, elsewhere.id, owner) is False


@pytest.mark.integration
@pytest.mark.django_db
class TestDefaultVisibility:
    def test_a_board_inserted_without_visibility_is_a_workspace_board(self) -> None:
        # What the previous release's INSERT gets during the deploy (K281):
        # raw SQL that does not name the column, so only the database
        # default can fill it (the factory would go through default=).
        workspace = WorkspaceFactory.create()
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO boards_board (workspace_id, name, created_at, revision, key_prefix,"
                " next_task_number) VALUES (%s, 'Old release', now(), 0, 'O', 1) RETURNING id",
                [workspace.id],
            )
            (board_id,) = cursor.fetchone()

        board = Board.objects.get(pk=board_id)
        assert (board.visibility, board.team_id) == (BoardVisibility.WORKSPACE, None)


@pytest.mark.integration
@pytest.mark.django_db
class TestOpenerIds:
    def test_the_people_of_the_workspace_who_open_a_private_board(self) -> None:
        workspace = WorkspaceFactory.create()
        growth = _team(workspace.id)
        board = _board(workspace.id, BoardVisibility.PRIVATE, growth)
        owner = _person(workspace.id, Role.OWNER)
        member = _person(workspace.id, Role.MEMBER)
        leader = _person(workspace.id, Role.MEMBER)
        _person(workspace.id, Role.MEMBER)
        board_access_gateway.add_member(board.id, member)
        TeamMemberFactory.create(team=growth, person_id=leader, is_leader=True)
        TeamMemberFactory.create(team=growth, person_id=_person(workspace.id, Role.MEMBER))

        assert board_access_gateway.opener_ids(workspace.id, board.id) == {owner, member, leader}

    def test_everyone_of_the_workspace_opens_a_workspace_board(self) -> None:
        workspace = WorkspaceFactory.create()
        board = _board(workspace.id, BoardVisibility.WORKSPACE)
        people = {_person(workspace.id, Role.MEMBER), _person(workspace.id, Role.OWNER)}
        _person(WorkspaceFactory.create().id, Role.OWNER)

        assert board_access_gateway.opener_ids(workspace.id, board.id) == people

    def test_no_one_through_rows_left_by_someone_who_left(self) -> None:
        workspace = WorkspaceFactory.create()
        growth = _team(workspace.id)
        board = _board(workspace.id, BoardVisibility.PRIVATE, growth)
        gone, led = UserFactory.create(), UserFactory.create()
        board_access_gateway.add_member(board.id, gone.id)
        TeamMemberFactory.create(team=growth, person=led, is_leader=True)

        assert board_access_gateway.opener_ids(workspace.id, board.id) == set()

    def test_no_one_for_a_board_of_another_workspace(self) -> None:
        workspace = WorkspaceFactory.create()
        _person(workspace.id, Role.OWNER)
        elsewhere = _board(WorkspaceFactory.create().id, BoardVisibility.WORKSPACE)

        assert board_access_gateway.opener_ids(workspace.id, elsewhere.id) == set()
