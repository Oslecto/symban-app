import pytest

from apps.boards._access_helpers import team
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.exceptions import AccessChangeNotAllowed, LastPrivateMember
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import remove_board_member
from apps.dispatches._routing_helpers import Workspace
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestRemoveBoardMember:
    def test_the_creator_removes_a_member(self) -> None:
        t = team(BoardVisibility.PRIVATE)
        board_access_gateway.add_member(t.board_id, t.member)

        removed = remove_board_member.execute(
            t.workspace_id, t.board_id, t.member, actor=t.as_(t.creator)
        )

        assert removed is True
        assert board_access_gateway.member_ids(t.board_id) == [t.creator]

    def test_refuses_the_last_member_of_a_private_board(self) -> None:
        t = team(BoardVisibility.PRIVATE)

        with pytest.raises(LastPrivateMember):
            remove_board_member.execute(t.workspace_id, t.board_id, t.creator, actor=t.as_(t.owner))

        assert board_access_gateway.member_ids(t.board_id) == [t.creator]

    def test_removes_the_last_member_of_a_workspace_board(self) -> None:
        t = team()

        remove_board_member.execute(t.workspace_id, t.board_id, t.creator, actor=t.as_(t.owner))

        assert board_access_gateway.member_ids(t.board_id) == []

    def test_a_member_who_did_not_create_it_may_not(self) -> None:
        t = team(BoardVisibility.PRIVATE)
        board_access_gateway.add_member(t.board_id, t.member)

        with pytest.raises(AccessChangeNotAllowed):
            remove_board_member.execute(
                t.workspace_id, t.board_id, t.creator, actor=t.as_(t.member)
            )

    def test_idempotent_twice_removes_once_and_publishes_once(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        owner = MembershipFactory.create(workspace_id=ws.id, role=Role.OWNER).user_id
        person = MembershipFactory.create(workspace_id=ws.id).user_id
        board_id = ws.task.column.board_id
        board_access_gateway.add_member(board_id, person)
        actor = team().as_(owner)

        results = [
            remove_board_member.execute(ws.id, board_id, person, actor=actor) for _ in range(2)
        ]

        [row] = ws.rows()
        assert results == [True, False]
        assert row.payload["change"]["details"]["removed"]["id"] == person
