from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.tasks._recipient_helpers import directed_request
from apps.tasks._stalled_helpers import newest_entry_at, quiet_for, status_changed_at
from apps.tasks._status_via_helpers import oauth_auth, token_auth
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.cards import WaitingRequest
from apps.tasks.domain.dependencies import Dependency
from apps.tasks.domain.details import TaskDetail
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.statuses import AgentStatus, StatusVia, ViaKind
from apps.tasks.domain.subtasks import ParentRef, Progress, Subtask
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import (
    assign_task,
    get_task,
    request_approval,
    set_agent_status,
    set_task_dependencies,
)
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory, a_person
from core import request_credential

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.mark.integration
@pytest.mark.django_db
class TestGetTask:
    def test_returns_the_task_with_its_board_and_column(self) -> None:
        task = TaskFactory.create(
            title="Spec", description="Write it", position=0, column__name="Doing"
        )

        detail = get_task.execute(task.column.board.workspace_id, task.id)

        assert detail == TaskDetail(
            id=task.pk,
            key=task.key,
            board_id=task.column.board_id,
            column_id=task.column_id,
            column_name="Doing",
            position=0,
            title="Spec",
            description="Write it",
            # The board's only column is its last one.
            done=True,
            done_column_id=task.column_id,
            done_column_name="Doing",
        )

    def test_includes_assignees_their_status_and_the_open_request(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        agent = AgentFactory.create(workspace_id=workspace_id, name="Coder", color="blue")
        user = MembershipFactory.create(workspace_id=workspace_id, user__first_name="Ana").user
        assign_task.execute(workspace_id, task.id, Actor.person(user.pk), actor=a_person())
        assign_task.execute(workspace_id, task.id, Actor.agent(agent.pk), actor=a_person())
        set_agent_status.execute(Actor.agent(agent.pk), task.id, AgentStatus.WORKING)
        request = request_approval.execute(
            Actor.agent(agent.pk), workspace_id, task.id, "Ship it?", "Ship", "e-1"
        )

        detail = get_task.execute(workspace_id, task.id)

        assert [(a.actor, a.name, a.status) for a in detail.assignees] == [
            (Actor.person(user.pk), "Ana", AgentStatus.NONE),
            (Actor.agent(agent.pk), "Coder", AgentStatus.WORKING),
        ]
        assert detail.waiting == WaitingRequest(
            id=request.pk,
            question="Ship it?",
            action_label="Ship",
            agent_id=agent.pk,
            agent_name="Coder",
        )

    def test_a_working_agent_on_a_quiet_task_is_stalled(self) -> None:
        # K70: what the modal and the get_task tool read.
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        agent = Actor.agent(AgentFactory.create(board=task.column.board).pk)
        assign_task.execute(workspace_id, task.id, agent, actor=agent)
        set_agent_status.execute(agent, task.id, AgentStatus.WORKING)
        quiet_since = quiet_for(task.id, timedelta(minutes=31))

        detail = get_task.execute(workspace_id, task.id)

        assert (detail.last_activity_at, detail.stalled) == (quiet_since, True)
        [assignee] = detail.assignees
        since = status_changed_at(task.id, agent.id)
        assert (assignee.status_since, assignee.signal) == (since, "stalled")

    def test_a_recent_task_is_not_stalled(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        agent = Actor.agent(AgentFactory.create(board=task.column.board).pk)
        assign_task.execute(workspace_id, task.id, agent, actor=agent)
        set_agent_status.execute(agent, task.id, AgentStatus.WORKING)

        detail = get_task.execute(workspace_id, task.id)

        assert (detail.last_activity_at, detail.stalled) == (newest_entry_at(task.id), False)

    def test_hides_a_task_of_another_workspace_like_a_missing_one(self) -> None:
        task = TaskFactory.create()
        other_workspace_id = WorkspaceFactory.create().id

        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            get_task.execute(other_workspace_id, task.id)
        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            get_task.execute(task.column.board.workspace_id, task.id + 1)


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtasks:
    def test_a_task_without_subtasks_or_parent_has_neither(self) -> None:
        task = TaskFactory.create()

        detail = get_task.execute(task.column.board.workspace_id, task.pk)

        assert (detail.parent, detail.subtasks, detail.progress) == (None, (), None)

    def test_a_parent_lists_its_subtasks_in_creation_order_with_progress(self) -> None:
        family = a_family()
        shipped = family.subtask("K54.1", family.done)
        waiting = family.subtask("K54.2", family.doing)
        dropped = family.subtask("K54.3", family.todo, archived=True)
        filed = family.subtask("K54.4", family.done, archived=True)
        family.wait_on(waiting)

        detail = get_task.execute(family.workspace_id, family.parent.pk)

        assert detail.subtasks == (
            Subtask(shipped.pk, "K54.1", "K54.1", family.done.pk, "Pronto", False, False, True, 2),
            Subtask(waiting.pk, "K54.2", "K54.2", family.doing.pk, "Doing", False, True, False, 1),
            Subtask(dropped.pk, "K54.3", "K54.3", family.todo.pk, "To do", True, False, False, 0),
            Subtask(filed.pk, "K54.4", "K54.4", family.done.pk, "Pronto", True, False, True, 2),
        )
        assert detail.progress == Progress(done=2, total=3, waiting=1)
        assert detail.parent is None

    def test_a_subtask_names_its_parent_and_column(self) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.doing)

        detail = get_task.execute(family.workspace_id, child.pk)

        assert detail.parent == ParentRef(
            family.parent.pk, family.parent.key, "K54", family.todo.pk, "To do"
        )
        assert (detail.subtasks, detail.progress) == ((), None)

    def test_a_subtask_reads_its_parents_progress_and_the_last_column(self) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.doing)
        family.subtask("K54.2", family.done)

        detail = get_task.execute(family.workspace_id, child.pk)

        assert detail.parent_progress == Progress(done=1, total=2, waiting=0)
        assert (detail.done, detail.done_column_id, detail.done_column_name) == (
            False,
            family.done.pk,
            "Pronto",
        )
        assert get_task.execute(family.workspace_id, family.parent.pk).parent_progress is None


@pytest.mark.integration
@pytest.mark.django_db
class TestDependencies:
    def test_a_task_without_dependencies_is_not_blocked(self) -> None:
        family = a_family()

        detail = get_task.execute(family.workspace_id, family.parent.pk)

        assert (detail.depends_on, detail.blocks, detail.blocked) == ((), (), False)

    def test_lists_what_it_depends_on_with_done_and_what_it_blocks(self) -> None:
        family = a_family()
        task = TaskFactory.create(title="Ship", key="K231", column=family.todo)
        building = TaskFactory.create(title="Build", key="K230", column=family.doing)
        tested = TaskFactory.create(title="Test", key="K232", column=family.done)
        later = TaskFactory.create(title="Announce", key="K233", column=family.todo)
        set_task_dependencies.execute(
            family.workspace_id, task.pk, [building.pk, tested.pk], actor=a_person()
        )
        set_task_dependencies.execute(family.workspace_id, later.pk, [task.pk], actor=a_person())

        detail = get_task.execute(family.workspace_id, task.pk)

        assert detail.depends_on == (
            Dependency(building.pk, "K230", "Build", family.doing.pk, "Doing", done=False),
            Dependency(tested.pk, "K232", "Test", family.done.pk, "Pronto", done=True),
        )
        assert (detail.blocks, detail.blocked) == (("K233",), True)

    def test_is_not_blocked_once_every_dependency_is_done(self) -> None:
        family = a_family()
        task = TaskFactory.create(column=family.todo)
        tested = TaskFactory.create(column=family.done)
        set_task_dependencies.execute(family.workspace_id, task.pk, [tested.pk], actor=a_person())

        assert get_task.execute(family.workspace_id, task.pk).blocked is False


def _working_via(task: "Task", auth: AuthContext) -> Actor:
    workspace_id = task.column.board.workspace_id
    agent = Actor.agent(AgentFactory.create(board=task.column.board).pk)
    assign_task.execute(workspace_id, task.id, agent, actor=agent)
    with request_credential.bound(auth):
        set_agent_status.execute(agent, task.id, AgentStatus.WORKING)
    return agent


@pytest.mark.integration
@pytest.mark.django_db
class TestStatusVia:
    """K240: whose connection the agent's current status came through."""

    def test_an_oauth_connection_names_its_person(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        ana = UserFactory.create(first_name="Ana", last_name="Souza")
        _working_via(task, oauth_auth(workspace_id, ana.pk))

        [assignee] = get_task.execute(workspace_id, task.id).assignees

        assert assignee.via == StatusVia(ViaKind.PERSON, "Ana Souza")

    def test_a_workspace_token_names_its_label(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        _working_via(task, token_auth(workspace_id, "Claude desktop"))

        [assignee] = get_task.execute(workspace_id, task.id).assignees

        assert assignee.via == StatusVia(ViaKind.TOKEN, "Claude desktop")

    def test_a_status_set_through_no_connection_has_none(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        agent = _working_via(task, AuthContext.for_agent_token(workspace_id, 41, 1))

        [assignee] = get_task.execute(workspace_id, task.id).assignees

        assert (assignee.actor, assignee.via) == (agent, None)

    def test_a_connection_whose_person_was_deleted_names_nobody(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        ana = UserFactory.create(first_name="Ana")
        _working_via(task, oauth_auth(workspace_id, ana.pk))
        ana.delete()

        [assignee] = get_task.execute(workspace_id, task.id).assignees

        assert assignee.via is None


@pytest.mark.integration
@pytest.mark.django_db
def test_the_open_request_names_the_person_asked() -> None:
    directed = directed_request()

    task = get_task.execute(directed.workspace_id, directed.task_id)

    assert task.waiting is not None
    assert task.waiting.to == directed.person
