import pytest

from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory, BoardMemberFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import list_people
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestListPeople:
    def test_lists_only_the_people_of_the_agent_workspace_by_name(self) -> None:
        mine, theirs = WorkspaceFactory.create(), WorkspaceFactory.create()
        bruno = UserFactory.create(first_name="Bruno", last_name="Example")
        ana = UserFactory.create(first_name="ana", last_name="Example")
        MembershipFactory.create(user=bruno, workspace=mine, role="owner")
        MembershipFactory.create(user=ana, workspace=mine)
        MembershipFactory.create(workspace=theirs)

        result = list_people.TOOL.handler(FakeAgent(workspace_id=mine.id), {})

        assert result == {
            "people": [
                {"id": ana.pk, "name": "ana Example", "role": "member"},
                {"id": bruno.pk, "name": "Bruno Example", "role": "owner"},
            ]
        }

    def test_is_empty_for_a_workspace_without_people(self) -> None:
        agent = FakeAgent(workspace_id=WorkspaceFactory.create().id)

        assert list_people.TOOL.handler(agent, {}) == {"people": []}

    def test_with_a_board_lists_only_the_people_who_open_it(self) -> None:
        # K412: who a task of the board can be assigned or mention.
        workspace = WorkspaceFactory.create()
        board = BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE)
        added = MembershipFactory.create(workspace=workspace, user__first_name="Added").user
        owner = MembershipFactory.create(
            workspace=workspace, user__first_name="Owner", role="owner"
        ).user
        MembershipFactory.create(workspace=workspace, user__first_name="Nobody")
        BoardMemberFactory.create(board=board, person=added)

        result = list_people.TOOL.handler(
            FakeAgent(workspace_id=workspace.id), {"board_id": board.id}
        )

        assert [person["id"] for person in result["people"]] == [added.pk, owner.pk]
