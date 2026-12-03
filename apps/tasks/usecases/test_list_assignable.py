import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent
from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.gateways import board_access_gateway
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.usecases import assign_task, create_task, list_assignable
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
class TestListAssignable:
    def test_offers_workspace_people_then_agents_not_yet_assigned(self) -> None:
        column = ColumnFactory.create()
        workspace = column.board.workspace
        task = create_task.execute(
            workspace.id, column.id, TaskData(title="Call"), actor=a_person()
        )
        bruno = MembershipFactory.create(
            workspace=workspace, user=UserFactory.create(first_name="Bruno")
        ).user
        ana = MembershipFactory.create(
            workspace=workspace, user=UserFactory.create(first_name="Ana")
        ).user
        sdr = AgentFactory.create(workspace=workspace, name="SDR")
        coder = AgentFactory.create(workspace=workspace, name="Coder")
        MembershipFactory.create(user=UserFactory.create(first_name="Outsider"))
        AgentFactory.create(name="Their agent")
        assign_task.execute(
            workspace.id, task.id, Actor.person(bruno.id), actor=Actor.person(bruno.id)
        )
        assign_task.execute(workspace.id, task.id, Actor.agent(sdr.id), actor=Actor.agent(sdr.id))

        options = list_assignable.execute(workspace.id, task.id)

        assert [(o.actor, o.name) for o in options] == [
            (Actor.person(ana.id), "Ana"),
            (Actor.agent(coder.id), "Coder"),
        ]

    def test_does_not_offer_an_archived_agent(self) -> None:
        # K109: the UI picker, like assign_task, leaves archived agents out.
        column = ColumnFactory.create()
        workspace = column.board.workspace
        task = create_task.execute(
            workspace.id, column.id, TaskData(title="Call"), actor=a_person()
        )
        coder = AgentFactory.create(workspace=workspace, name="Coder")
        retired = AgentFactory.create(workspace=workspace, name="Retired")
        archive_agent.execute(workspace.id, retired.id, actor=a_person())

        options = list_assignable.execute(workspace.id, task.id)

        assert [o.actor for o in options if o.actor.is_agent] == [Actor.agent(coder.id)]

    def test_offers_only_the_agents_of_the_task_board(self) -> None:
        # K57.3: an agent of another board cannot be assigned, so it is not
        # offered; people are of the workspace and stay.
        column = ColumnFactory.create()
        workspace = column.board.workspace
        task = create_task.execute(
            workspace.id, column.id, TaskData(title="Call"), actor=a_person()
        )
        coder = AgentFactory.create(workspace=workspace, name="Coder")
        security = BoardFactory.create(workspace=workspace)
        AgentFactory.create(board=security, name="Scanner")

        options = list_assignable.execute(workspace.id, task.id)

        assert [o.actor for o in options if o.actor.is_agent] == [Actor.agent(coder.id)]

    def test_offers_only_the_people_who_open_the_task_board(self) -> None:
        # K412: a member added by name, an Owner and a leader of the board's
        # team open a private board; the rest of the workspace does not.
        workspace = WorkspaceFactory.create()
        growth = TeamFactory.create(workspace=workspace)
        board = BoardFactory.create(
            workspace=workspace, visibility=BoardVisibility.PRIVATE, team=growth
        )
        task = create_task.execute(
            workspace.id,
            ColumnFactory.create(board=board).id,
            TaskData(title="Call"),
            actor=a_person(),
        )
        added, _owner, leader = (
            MembershipFactory.create(workspace=workspace, user__first_name=name, role=role).user
            for name, role in [("Added", "member"), ("Owner", "owner"), ("Leader", "member")]
        )
        board_access_gateway.add_member(board.id, added.pk)
        TeamMemberFactory.create(team=growth, person=leader, is_leader=True)
        TeamMemberFactory.create(
            team=growth,
            person=MembershipFactory.create(workspace=workspace, user__first_name="Team").user,
        )
        MembershipFactory.create(workspace=workspace, user__first_name="Nobody")

        options = list_assignable.execute(workspace.id, task.id)

        assert [o.name for o in options if not o.actor.is_agent] == ["Added", "Leader", "Owner"]

    def test_hides_a_task_of_another_workspace(self) -> None:
        column = ColumnFactory.create()
        task = create_task.execute(
            column.board.workspace_id, column.id, TaskData(title="Secret"), actor=a_person()
        )

        with pytest.raises(TaskNotFound):
            list_assignable.execute(WorkspaceFactory.create().id, task.id)
