import pytest

from apps.boards._access_helpers import squad, team
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.exceptions import AccessChangeNotAllowed, NotAWorkspacePerson
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import add_board_member, set_board_visibility
from apps.dispatches._routing_helpers import Workspace
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, UserFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestAddBoardMember:
    def test_the_creator_adds_a_person_of_the_workspace(self) -> None:
        t = team(BoardVisibility.PRIVATE)

        added = add_board_member.execute(
            t.workspace_id, t.board_id, t.member, actor=t.as_(t.creator)
        )

        assert added is True
        assert board_access_gateway.member_ids(t.board_id) == sorted([t.creator, t.member])

    def test_an_owner_adds_a_person(self) -> None:
        t = team(BoardVisibility.PRIVATE)

        add_board_member.execute(t.workspace_id, t.board_id, t.member, actor=t.as_(t.owner))

        assert t.member in board_access_gateway.member_ids(t.board_id)

    def test_a_leader_of_its_team_adds_a_person_from_outside_the_team(self) -> None:
        # K398.4: request 449 decision 10, request 464 default 2.
        t = team()
        s = squad(t)
        set_board_visibility.execute(
            t.workspace_id,
            t.board_id,
            BoardVisibility.TEAM,
            team_id=s.team_id,
            actor=t.as_(t.owner),
        )

        add_board_member.execute(t.workspace_id, t.board_id, t.member, actor=t.as_(s.leader))

        assert t.member in board_access_gateway.member_ids(t.board_id)

    def test_a_member_who_did_not_create_it_may_not(self) -> None:
        t = team()

        with pytest.raises(AccessChangeNotAllowed):
            add_board_member.execute(t.workspace_id, t.board_id, t.member, actor=t.as_(t.member))

        assert board_access_gateway.member_ids(t.board_id) == [t.creator]

    def test_refuses_someone_outside_the_workspace(self) -> None:
        t = team(BoardVisibility.PRIVATE)
        stranger = UserFactory.create().pk

        with pytest.raises(NotAWorkspacePerson, match="Only people of this workspace"):
            add_board_member.execute(t.workspace_id, t.board_id, stranger, actor=t.as_(t.owner))

        assert board_access_gateway.member_ids(t.board_id) == [t.creator]

    def test_idempotent_twice_keeps_one_row_and_one_change(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        owner = MembershipFactory.create(workspace_id=ws.id, role=Role.OWNER).user_id
        person = MembershipFactory.create(workspace_id=ws.id).user_id
        board_id = ws.task.column.board_id
        actor = team().as_(owner)

        results = [add_board_member.execute(ws.id, board_id, person, actor=actor) for _ in range(2)]

        [row] = ws.rows()
        assert results == [True, False]
        assert board_access_gateway.member_ids(board_id) == [person]
        assert row.event == "board.access_changed"
        assert row.payload["change"]["details"]["added"]["id"] == person
