from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentArchived
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent
from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory, BoardMemberFactory
from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.usecases import list_deliveries
from apps.integrations.factories import IntegrationFactory
from apps.tasks._activity_helpers import timeline
from apps.tasks.domain.exceptions import (
    AssigneeHasNoAccess,
    AssigneeNotInWorkspace,
    AssigneeOnAnotherBoard,
    IntegrationNotAssignable,
    ReplaceNeedsAgent,
    TaskNotFound,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.models import TaskAssignee
from apps.tasks.usecases import assign_task, unassign_task
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _workspace_id(task: "Task") -> int:
    return task.column.board.workspace_id


def _person_in(workspace_id: int) -> Actor:
    return Actor.person(MembershipFactory.create(workspace_id=workspace_id).user_id)


def _agent_in(workspace_id: int) -> Actor:
    return Actor.agent(AgentFactory.create(workspace_id=workspace_id).id)


def _assignees(task: "Task") -> list[tuple[int | None, int | None, str]]:
    rows = TaskAssignee.objects.filter(task=task).order_by("pk")
    return [(row.person_id, row.agent_id, row.agent_status) for row in rows]


@pytest.mark.integration
@pytest.mark.django_db
class TestAssignTask:
    def test_assigns_two_people_and_an_agent(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        ana, bruno = _person_in(workspace_id), _person_in(workspace_id)
        coder = _agent_in(workspace_id)

        for assignee in (ana, bruno, coder):
            assign_task.execute(workspace_id, task.id, assignee, actor=assignee)

        assert _assignees(task) == [
            (ana.id, None, "none"),
            (bruno.id, None, "none"),
            (None, coder.id, "none"),
        ]

    def test_an_integration_is_never_assigned(self, task: "Task") -> None:
        # K134.2: it only acts. A member whose user id is the integration's
        # must not be assigned in its place either.
        workspace_id = _workspace_id(task)
        integration = IntegrationFactory.create(column=task.column)
        MembershipFactory.create(workspace_id=workspace_id, user__id=integration.pk)

        with pytest.raises(IntegrationNotAssignable):
            assign_task.execute(
                workspace_id, task.id, Actor.integration(integration.pk), actor=a_person()
            )

        assert (_assignees(task), timeline(task.id)) == ([], [])

    def test_idempotent_assign_keeps_one_row_and_the_agent_status(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        coder = _agent_in(workspace_id)
        assign_task.execute(workspace_id, task.id, coder, actor=coder)
        TaskAssignee.objects.filter(agent_id=coder.id).update(agent_status="working")

        assign_task.execute(workspace_id, task.id, coder, actor=coder)

        assert _assignees(task) == [(None, coder.id, "working")]

    def test_rejects_a_person_outside_the_workspace(self, task: "Task") -> None:
        stranger = _person_in(WorkspaceFactory.create().id)

        with pytest.raises(AssigneeNotInWorkspace, match=r"^Only people and agents"):
            assign_task.execute(_workspace_id(task), task.id, stranger, actor=stranger)

        assert _assignees(task) == []

    def test_rejects_an_agent_of_another_workspace(self, task: "Task") -> None:
        stranger = _agent_in(WorkspaceFactory.create().id)
        # Assigned by a person of the task's workspace: an agent actor of
        # another workspace would be refused first, as of another board (K57.4).
        actor = _person_in(_workspace_id(task))

        with pytest.raises(AssigneeNotInWorkspace):
            assign_task.execute(_workspace_id(task), task.id, stranger, actor=actor)

        assert _assignees(task) == []

    def test_rejects_a_task_of_another_workspace(self, task: "Task") -> None:
        other = WorkspaceFactory.create().id

        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            assign_task.execute(other, task.id, _person_in(other), actor=_person_in(other))

        assert _assignees(task) == []

    def test_rejects_an_archived_agent_and_changes_nothing(self, task: "Task") -> None:
        # K109: an archived agent is retired; restore it to give it work.
        agent = _agent_in(_workspace_id(task))
        archive_agent.execute(_workspace_id(task), agent.id, actor=a_person())

        with pytest.raises(AgentArchived, match=rf"^Agent {agent.id} is archived"):
            assign_task.execute(_workspace_id(task), task.id, agent, actor=a_person())

        assert _assignees(task) == []
        assert timeline(task.id) == []

    def test_rejects_an_agent_of_another_board_and_changes_nothing(self, task: "Task") -> None:
        # K57.3: an agent works on its own board, whose playbook it reads.
        board = task.column.board
        board.name = "Kanban IA"
        board.save()
        security = BoardFactory.create(workspace_id=board.workspace_id, name="Security")
        scanner = AgentFactory.create(board=security)

        with pytest.raises(
            AssigneeOnAnotherBoard,
            match=(
                rf'^agent_id {scanner.id} belongs to board "Security", not to this '
                rf'task\'s board "Kanban IA" \(list_agents with board_id={board.id}\)\.$'
            ),
        ):
            assign_task.execute(
                board.workspace_id, task.id, Actor.agent(scanner.id), actor=a_person()
            )

        assert _assignees(task) == []
        assert timeline(task.id) == []

    def test_idempotent_for_an_agent_of_another_board_assigned_before_k57(
        self, task: "Task"
    ) -> None:
        # Assignments made before agents had boards stay; assigning again
        # still changes nothing, as for any assignee already on the task.
        security = BoardFactory.create(workspace_id=_workspace_id(task))
        claude = AgentFactory.create(board=security)
        TaskAssignee.objects.create(task=task, agent_id=claude.id, agent_status="working")

        assign_task.execute(_workspace_id(task), task.id, Actor.agent(claude.id), actor=a_person())

        assert _assignees(task) == [(None, claude.id, "working")]
        assert timeline(task.id) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestUnassignTask:
    def test_removes_only_that_assignee(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        ana, coder = _person_in(workspace_id), _agent_in(workspace_id)
        for assignee in (ana, coder):
            assign_task.execute(workspace_id, task.id, assignee, actor=assignee)

        unassign_task.execute(workspace_id, task.id, ana, actor=a_person())

        assert _assignees(task) == [(None, coder.id, "none")]

    def test_reassigned_agent_starts_without_status(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        coder = _agent_in(workspace_id)
        assign_task.execute(workspace_id, task.id, coder, actor=coder)
        TaskAssignee.objects.filter(agent_id=coder.id).update(agent_status="error")

        unassign_task.execute(workspace_id, task.id, coder, actor=a_person())
        assign_task.execute(workspace_id, task.id, coder, actor=coder)

        assert _assignees(task) == [(None, coder.id, "none")]

    def test_idempotent_unassign_of_someone_not_assigned(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        ana, bruno = _person_in(workspace_id), _person_in(workspace_id)
        assign_task.execute(workspace_id, task.id, ana, actor=ana)
        unassign_task.execute(workspace_id, task.id, ana, actor=a_person())

        unassign_task.execute(workspace_id, task.id, ana, actor=a_person())
        unassign_task.execute(workspace_id, task.id, bruno, actor=a_person())

        assert _assignees(task) == []

    def test_does_not_tell_a_person_and_an_agent_with_the_same_id_apart_wrongly(
        self, task: "Task"
    ) -> None:
        workspace_id = _workspace_id(task)
        coder = _agent_in(workspace_id)
        assign_task.execute(workspace_id, task.id, coder, actor=coder)

        unassign_task.execute(workspace_id, task.id, Actor.person(coder.id), actor=a_person())

        assert _assignees(task) == [(None, coder.id, "none")]

    def test_rejects_a_task_of_another_workspace(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        ana = _person_in(workspace_id)
        assign_task.execute(workspace_id, task.id, ana, actor=ana)

        with pytest.raises(TaskNotFound):
            unassign_task.execute(WorkspaceFactory.create().id, task.id, ana, actor=a_person())

        assert _assignees(task) == [(ana.id, None, "none")]


@pytest.mark.integration
@pytest.mark.django_db
class TestAssigneeActivity:
    def test_records_who_assigned_whom_by_name(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        coder = AgentFactory.create(workspace_id=workspace_id, name="Coder")
        ana = MembershipFactory.create(
            workspace_id=workspace_id, user__first_name="Ana", user__last_name="Lima"
        ).user_id

        assign_task.execute(workspace_id, task.id, Actor.agent(coder.id), actor=Actor.person(ana))
        assign_task.execute(workspace_id, task.id, Actor.person(ana), actor=Actor.agent(coder.id))

        assert timeline(task.id) == [
            (
                "assigned",
                Actor.person(ana),
                "",
                {"assignee": {"kind": "agent", "id": coder.id, "name": "Coder"}},
            ),
            (
                "assigned",
                Actor.agent(coder.id),
                "",
                {"assignee": {"kind": "person", "id": ana, "name": "Ana Lima"}},
            ),
        ]

    def test_an_integration_is_the_author_of_its_assignment(self, task: "Task") -> None:
        # K134.2: an integration's responsible agent is assigned in its name.
        workspace_id = _workspace_id(task)
        coder = AgentFactory.create(board=task.column.board, name="Coder")
        integration = IntegrationFactory.create(column=task.column)
        sentry = Actor.integration(integration.pk)

        assign_task.execute(workspace_id, task.id, Actor.agent(coder.id), actor=sentry)

        assert timeline(task.id) == [
            (
                "assigned",
                sentry,
                "",
                {"assignee": {"kind": "agent", "id": coder.id, "name": "Coder"}},
            )
        ]

    def test_records_an_unassignment(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        coder = AgentFactory.create(workspace_id=workspace_id, name="Coder")
        assign_task.execute(workspace_id, task.id, Actor.agent(coder.id), actor=a_person())

        remover = a_person()

        unassign_task.execute(workspace_id, task.id, Actor.agent(coder.id), actor=remover)

        assert timeline(task.id)[1] == (
            "unassigned",
            remover,
            "",
            {"assignee": {"kind": "agent", "id": coder.id, "name": "Coder"}},
        )

    def test_replays_record_one_entry_each(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        ana = _person_in(workspace_id)

        for _ in range(2):
            assign_task.execute(workspace_id, task.id, ana, actor=ana)
        for _ in range(2):
            unassign_task.execute(workspace_id, task.id, ana, actor=ana)

        assert [entry[0] for entry in timeline(task.id)] == ["assigned", "unassigned"]


@pytest.mark.integration
@pytest.mark.django_db
class TestAssignTaskReplace:
    """K220: replace=True swaps the task's other agents for the one
    assigned; people stay."""

    def test_replace_drops_the_other_agents_and_keeps_people(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        ana, dev, review = (
            _person_in(workspace_id),
            _agent_in(workspace_id),
            _agent_in(workspace_id),
        )
        for assignee in (ana, dev):
            assign_task.execute(workspace_id, task.id, assignee, actor=a_person())
        TaskAssignee.objects.filter(agent_id=dev.id).update(agent_status="working")

        assign_task.execute(workspace_id, task.id, review, actor=a_person(), replace=True)

        assert _assignees(task) == [(ana.id, None, "none"), (None, review.id, "none")]

    def test_replace_records_each_removal_and_wakes_only_the_new_agent(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        dev, review = agent_with_webhook(task), agent_with_webhook(task)
        assign_task.execute(workspace_id, task.id, Actor.agent(dev.id), actor=a_person())
        mover = a_person()

        assign_task.execute(
            workspace_id, task.id, Actor.agent(review.id), actor=mover, replace=True
        )

        assert timeline(task.id)[1:] == [
            (
                "assigned",
                mover,
                "",
                {"assignee": {"kind": "agent", "id": review.id, "name": review.name}},
            ),
            (
                "unassigned",
                mover,
                "",
                {"assignee": {"kind": "agent", "id": dev.id, "name": dev.name}},
            ),
        ]
        assert (_events(dev.id), _events(review.id)) == (["task.assigned"], ["task.assigned"])

    def test_without_replace_it_only_adds(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        dev, review = _agent_in(workspace_id), _agent_in(workspace_id)
        assign_task.execute(workspace_id, task.id, dev, actor=a_person())

        assign_task.execute(workspace_id, task.id, review, actor=a_person())

        assert _assignees(task) == [(None, dev.id, "none"), (None, review.id, "none")]

    def test_replace_keeps_the_agent_already_assigned_and_its_status(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        dev, review = _agent_in(workspace_id), _agent_in(workspace_id)
        for agent in (dev, review):
            assign_task.execute(workspace_id, task.id, agent, actor=a_person())
        TaskAssignee.objects.filter(agent_id=review.id).update(agent_status="working")

        assign_task.execute(workspace_id, task.id, review, actor=review, replace=True)

        assert _assignees(task) == [(None, review.id, "working")]

    def test_replace_with_a_person_is_refused_and_changes_nothing(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        ana, dev = _person_in(workspace_id), _agent_in(workspace_id)
        assign_task.execute(workspace_id, task.id, dev, actor=a_person())

        with pytest.raises(ReplaceNeedsAgent, match="people are never replaced"):
            assign_task.execute(workspace_id, task.id, ana, actor=a_person(), replace=True)

        assert _assignees(task) == [(None, dev.id, "none")]

    def test_idempotent_replace_mirrors_one_final_state(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        dev, review = _agent_in(workspace_id), _agent_in(workspace_id)
        assign_task.execute(workspace_id, task.id, dev, actor=a_person())

        for _ in range(2):
            assign_task.execute(workspace_id, task.id, review, actor=a_person(), replace=True)

        assert _assignees(task) == [(None, review.id, "none")]
        assert [entry[0] for entry in timeline(task.id)] == ["assigned", "assigned", "unassigned"]


def _events(agent_id: int) -> list[str]:
    return [delivery.event for delivery in list_deliveries.execute(agent_id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestPrivateBoard:
    """K395.3: a person is assigned only to a task of a board they open."""

    def _private_task(self) -> "Task":
        board = BoardFactory.create(visibility=BoardVisibility.PRIVATE)
        return TaskFactory.create(column__board=board)

    def test_a_person_who_does_not_open_the_board_is_refused(self) -> None:
        task = self._private_task()
        outsider = _person_in(_workspace_id(task))

        with pytest.raises(AssigneeHasNoAccess, match="has no access to this board"):
            assign_task.execute(_workspace_id(task), task.id, outsider, actor=a_person())

        assert not TaskAssignee.objects.filter(task=task).exists()

    def test_a_member_of_the_board_is_assigned(self) -> None:
        task = self._private_task()
        member = _person_in(_workspace_id(task))
        BoardMemberFactory.create(board=task.column.board, person_id=member.id)

        assign_task.execute(_workspace_id(task), task.id, member, actor=a_person())

        assert TaskAssignee.objects.filter(task=task, person_id=member.id).exists()

    def test_an_owner_is_assigned_without_being_a_member(self) -> None:
        task = self._private_task()
        owner = MembershipFactory.create(workspace_id=_workspace_id(task), role=Role.OWNER)

        assign_task.execute(
            _workspace_id(task), task.id, Actor.person(owner.user_id), actor=a_person()
        )

        assert TaskAssignee.objects.filter(task=task, person_id=owner.user_id).exists()
