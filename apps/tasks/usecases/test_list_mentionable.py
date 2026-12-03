from uuid import uuid4

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.factories import BoardFactory
from apps.boards.gateways import board_access_gateway
from apps.tasks.usecases import list_mentionable
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    UserFactory,
    WorkspaceFactory,
    a_person,
)


@pytest.mark.integration
@pytest.mark.django_db
class TestListMentionable:
    def test_offers_the_workspace_people_then_the_active_agents_of_the_board(self) -> None:
        workspace = WorkspaceFactory.create()
        board = BoardFactory.create(workspace=workspace)
        bruno = MembershipFactory.create(
            workspace=workspace, user=UserFactory.create(first_name="Bruno")
        )
        ana = MembershipFactory.create(
            workspace=workspace, user=UserFactory.create(first_name="Ana"), image_id=uuid4()
        )
        MembershipFactory.create(user=UserFactory.create(first_name="Outsider"))
        design = AgentFactory.create(board=board, name="Design", color="blue", image_id=uuid4())
        retired = AgentFactory.create(board=board, name="Retired")
        archive_agent.execute(workspace.id, retired.id, actor=a_person())
        AgentFactory.create(board=BoardFactory.create(workspace=workspace), name="Elsewhere")

        found = list_mentionable.execute(workspace.id, board.id)

        assert [(c.actor, c.name, c.color, c.image_id) for c in found] == [
            (Actor.person(ana.user_id), "Ana", "", ana.image_id),
            (Actor.person(bruno.user_id), "Bruno", "", None),
            (Actor.agent(design.id), "Design", "blue", design.image_id),
        ]

    def test_offers_only_the_people_who_open_the_board(self) -> None:
        # K412: the same people the assignee picker offers.
        workspace = WorkspaceFactory.create()
        growth = TeamFactory.create(workspace=workspace)
        board = BoardFactory.create(
            workspace=workspace, visibility=BoardVisibility.PRIVATE, team=growth
        )
        added, _owner, leader = (
            MembershipFactory.create(workspace=workspace, user__first_name=name, role=role).user
            for name, role in [("Added", "member"), ("Owner", "owner"), ("Leader", "member")]
        )
        board_access_gateway.add_member(board.id, added.pk)
        TeamMemberFactory.create(team=growth, person=leader, is_leader=True)
        MembershipFactory.create(workspace=workspace, user__first_name="Nobody")

        found = list_mentionable.execute(workspace.id, board.id)

        assert [c.name for c in found] == ["Added", "Leader", "Owner"]

    def test_refuses_a_board_of_another_workspace(self) -> None:
        board = BoardFactory.create()

        with pytest.raises(BoardNotFound):
            list_mentionable.execute(WorkspaceFactory.create().id, board.id)
