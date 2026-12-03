import threading
import time
from collections.abc import Callable

import pytest
from django.db import connections, transaction
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import (
    ActingAgentOnAnotherBoard,
    ActingIntegrationOnAnotherBoard,
    AgentArchived,
)
from apps.agents.factories import AgentFactory
from apps.agents.gateways import event_gateway
from apps.agents.models import ProcessedEvent
from apps.boards._column_helpers import new_board
from apps.boards.domain.column_names import ColumnName
from apps.boards.domain.exceptions import (
    BoardIdWithoutColumnName,
    BoardNotFound,
    ColumnNameNeedsBoard,
    ColumnNameNotFound,
    ColumnNotFound,
)
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.models import Column
from apps.integrations.factories import IntegrationFactory
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks._mention_helpers import INVALID, cast, token
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import (
    AssigneeNotInWorkspace,
    AssigneeOnAnotherBoard,
    InvalidMention,
    InvalidTaskTitle,
    ParentArchived,
    ParentIsASubtask,
    ParentNotFound,
    ParentOnAnotherBoard,
    TagNotOnBoard,
    TaskTagLimit,
)
from apps.tasks.domain.tags import MAX_TAGS_PER_TASK
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Task, TaskAssignee, TaskTag
from apps.tasks.usecases import archive_task, create_tag, create_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTask:
    def test_persists_the_normalized_task_in_the_column(self) -> None:
        column = ColumnFactory.create()

        task = create_task.execute(
            column.board.workspace_id,
            column.id,
            TaskData(title="  Fix   login ", description="\nSteps:\n- one\n"),
            actor=a_person(),
        )

        persisted = Task.objects.get(pk=task.pk)
        assert (persisted.column_id, persisted.title, persisted.description) == (
            column.id,
            "Fix login",
            "Steps:\n- one",
        )

    def test_appends_each_new_task_at_the_end_of_its_column(self) -> None:
        column = ColumnFactory.create()
        other = ColumnFactory.create(board=column.board)
        workspace_id = column.board.workspace_id
        for title in ("A", "B"):
            create_task.execute(workspace_id, column.id, TaskData(title=title), actor=a_person())
        create_task.execute(workspace_id, other.id, TaskData(title="Elsewhere"), actor=a_person())
        create_task.execute(workspace_id, column.id, TaskData(title="C"), actor=a_person())

        rows = Task.objects.filter(column=column).order_by("position")
        assert [(t.title, t.position) for t in rows] == [("A", 0), ("B", 1), ("C", 2)]
        assert Task.objects.get(title="Elsewhere").position == 0

    def test_rejects_a_column_of_another_workspace(self) -> None:
        column = ColumnFactory.create()

        with pytest.raises(ColumnNotFound, match=r"^Column not found\.$"):
            create_task.execute(
                WorkspaceFactory.create().id, column.id, TaskData(title="A"), actor=a_person()
            )

        assert Task.objects.count() == 0

    def test_rejects_a_blank_title_without_writing(self) -> None:
        column = ColumnFactory.create()

        with pytest.raises(InvalidTaskTitle):
            create_task.execute(
                column.board.workspace_id, column.id, TaskData(title=" "), actor=a_person()
            )

        assert Task.objects.count() == 0


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTaskReplay:
    def test_replay_returns_the_first_task_and_creates_one(self) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        event = agent_event(AgentFactory.create(workspace_id=workspace_id).id, "evt-1")

        first = create_task.execute(
            workspace_id, column.id, TaskData(title="A"), event, actor=a_person()
        )
        replay = create_task.execute(
            workspace_id, column.id, TaskData(title="A"), event, actor=a_person()
        )

        assert replay.pk == first.pk
        assert list(Task.objects.values_list("title", flat=True)) == ["A"]
        assert ProcessedEvent.objects.get().result == {"task_id": first.pk}

    def test_replay_with_another_title_still_returns_the_first_task(self) -> None:
        # The event_id decides, not the payload: same key, same answer.
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        event = agent_event(AgentFactory.create(workspace_id=workspace_id).id, "evt-1")
        first = create_task.execute(
            workspace_id, column.id, TaskData(title="A"), event, actor=a_person()
        )

        replay = create_task.execute(
            workspace_id, column.id, TaskData(title="B"), event, actor=a_person()
        )

        assert (replay.pk, Task.objects.count()) == (first.pk, 1)

    def test_another_event_id_or_agent_creates_another_task(self) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        coder, reviewer = (AgentFactory.create(workspace_id=workspace_id) for _ in range(2))
        for agent_id, event_id in (
            (coder.id, "evt-1"),
            (coder.id, "evt-2"),
            (reviewer.id, "evt-1"),
        ):
            create_task.execute(
                workspace_id,
                column.id,
                TaskData(title="A"),
                agent_event(agent_id, event_id),
                actor=a_person(),
            )

        assert Task.objects.count() == 3

    def test_a_failed_call_does_not_burn_the_event_id(self) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        event = agent_event(AgentFactory.create(workspace_id=workspace_id).id, "evt-1")
        with pytest.raises(InvalidTaskTitle):
            create_task.execute(
                workspace_id, column.id, TaskData(title=" "), event, actor=a_person()
            )
        with pytest.raises(ColumnNotFound):
            create_task.execute(workspace_id, 999_999, TaskData(title="A"), event, actor=a_person())

        task = create_task.execute(
            workspace_id, column.id, TaskData(title="A"), event, actor=a_person()
        )

        assert ProcessedEvent.objects.get().result == {"task_id": task.pk}


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTaskActivity:
    def test_records_who_created_the_task_and_in_which_column(self) -> None:
        column = ColumnFactory.create(name="Inbox")
        ana = a_person()

        task = create_task.execute(
            column.board.workspace_id, column.id, TaskData(title="Spec"), actor=ana
        )

        assert timeline(task.pk) == [
            ("created", ana, "", {"column": {"id": column.id, "name": "Inbox"}})
        ]

    def test_an_integration_is_the_author_of_what_it_creates(self) -> None:
        # K134.2: a delivery's task names the integration, not who set it up.
        integration = IntegrationFactory.create(column__name="Inbox")
        sentry = Actor.integration(integration.pk)

        task = create_task.execute(
            integration.board.workspace_id,
            integration.column_id,
            TaskData(title="Crash"),
            actor=sentry,
        )

        assert timeline(task.pk) == [
            ("created", sentry, "", {"column": {"id": integration.column_id, "name": "Inbox"}})
        ]

    def test_an_integration_cannot_create_on_another_board(self) -> None:
        integration = IntegrationFactory.create()
        elsewhere = ColumnFactory.create(board__workspace=integration.board.workspace)

        with pytest.raises(ActingIntegrationOnAnotherBoard):
            create_task.execute(
                integration.board.workspace_id,
                elsewhere.id,
                TaskData(title="Crash"),
                actor=Actor.integration(integration.pk),
            )

        assert (Task.objects.count(), activity_count()) == (0, 0)

    def test_replay_records_one_entry(self) -> None:
        column = ColumnFactory.create()
        agent = Actor.agent(AgentFactory.create(workspace=column.board.workspace).id)
        event = agent_event(agent.id, "create-1")

        for _ in range(2):
            task = create_task.execute(
                column.board.workspace_id, column.id, TaskData(title="Spec"), event, actor=agent
            )

        assert [entry[:2] for entry in timeline(task.pk)] == [("created", agent)]

    def test_a_failure_after_the_entry_rolls_it_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        column = ColumnFactory.create()
        agent = Actor.agent(AgentFactory.create(workspace=column.board.workspace).id)

        def fail(*_: object) -> None:
            raise RuntimeError("database went away")

        monkeypatch.setattr(event_gateway, "save_result", fail)
        with pytest.raises(RuntimeError):
            create_task.execute(
                column.board.workspace_id,
                column.id,
                TaskData(title="Spec"),
                agent_event(agent.id, "create-1"),
                actor=agent,
            )

        assert (Task.objects.count(), activity_count()) == (0, 0)


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateSubtask:
    def test_creates_the_subtask_in_the_parents_column(self) -> None:
        parent = TaskFactory.create(title="K54")
        workspace_id = parent.column.board.workspace_id

        task = create_task.execute(
            workspace_id, None, TaskData(title="K54.1"), actor=a_person(), parent_id=parent.pk
        )

        persisted = Task.objects.get(pk=task.pk)
        assert (persisted.column_id, persisted.parent_id) == (parent.column_id, parent.pk)

    def test_a_given_column_of_the_board_wins_over_the_parents(self) -> None:
        parent = TaskFactory.create(title="K54")
        other = ColumnFactory.create(board=parent.column.board)

        task = create_task.execute(
            parent.column.board.workspace_id,
            other.id,
            TaskData(title="K54.1"),
            actor=a_person(),
            parent_id=parent.pk,
        )

        persisted = Task.objects.get(pk=task.pk)
        assert (persisted.column_id, persisted.parent_id) == (other.id, parent.pk)

    def test_names_the_parent_in_the_created_entry(self) -> None:
        parent = TaskFactory.create(title="K54")
        creator = a_person()

        task = create_task.execute(
            parent.column.board.workspace_id,
            None,
            TaskData(title="K54.1"),
            actor=creator,
            parent_id=parent.pk,
        )

        column = parent.column
        assert timeline(task.pk) == [
            (
                "created",
                creator,
                "",
                {
                    "column": {"id": column.id, "name": column.name},
                    "parent": {"id": parent.pk, "name": "K54"},
                },
            )
        ]

    def test_a_column_of_another_board_is_refused(self) -> None:
        parent = TaskFactory.create(title="K54")
        workspace_id = parent.column.board.workspace_id
        elsewhere = ColumnFactory.create(board__workspace_id=workspace_id)

        with pytest.raises(ParentOnAnotherBoard):
            create_task.execute(
                workspace_id,
                elsewhere.id,
                TaskData(title="K54.1"),
                actor=a_person(),
                parent_id=parent.pk,
            )

        assert Task.objects.filter(title="K54.1").count() == 0

    def test_a_subtask_cannot_be_the_parent(self) -> None:
        parent = TaskFactory.create(title="K54")
        workspace_id = parent.column.board.workspace_id
        child = create_task.execute(
            workspace_id, None, TaskData(title="K54.1"), actor=a_person(), parent_id=parent.pk
        )

        with pytest.raises(ParentIsASubtask):
            create_task.execute(
                workspace_id, None, TaskData(title="K54.1.1"), actor=a_person(), parent_id=child.pk
            )

        assert Task.objects.filter(title="K54.1.1").count() == 0

    def test_a_parent_of_another_workspace_is_not_found(self) -> None:
        foreign = TaskFactory.create()
        column = ColumnFactory.create()

        for column_id in (None, column.id):
            with pytest.raises(ParentNotFound):
                create_task.execute(
                    column.board.workspace_id,
                    column_id,
                    TaskData(title="K54.1"),
                    actor=a_person(),
                    parent_id=foreign.pk,
                )

        assert Task.objects.filter(title="K54.1").count() == 0

    def test_no_column_and_no_parent_is_a_missing_column(self) -> None:
        workspace = WorkspaceFactory.create()

        with pytest.raises(ColumnNotFound):
            create_task.execute(workspace.pk, None, TaskData(title="Lost"), actor=a_person())

    def test_replay_creates_one_subtask(self) -> None:
        parent = TaskFactory.create(title="K54")
        workspace_id = parent.column.board.workspace_id
        agent = AgentFactory.create(workspace_id=workspace_id)
        event = agent_event(agent.pk, "sub-1")

        first, second = (
            create_task.execute(
                workspace_id,
                None,
                TaskData(title="K54.1"),
                event,
                actor=Actor.agent(agent.pk),
                parent_id=parent.pk,
            )
            for _ in range(2)
        )

        assert first.pk == second.pk
        assert list(Task.objects.filter(parent=parent).values_list("pk", flat=True)) == [first.pk]
        assert [kind for kind, *_ in timeline(first.pk)] == ["created"]

    def test_an_archived_parent_takes_no_new_subtask(self) -> None:
        parent = TaskFactory.create(title="K54")
        workspace_id = parent.column.board.workspace_id
        archive_task.execute(workspace_id, parent.pk, actor=a_person())

        with pytest.raises(ParentArchived):
            create_task.execute(
                workspace_id, None, TaskData(title="K54.1"), actor=a_person(), parent_id=parent.pk
            )

        assert Task.objects.filter(title="K54.1").count() == 0


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTaskByColumnName:
    """K71: an agent names the column, with the board or a parent saying
    which board's columns the name is looked up in."""

    def test_creates_in_the_column_of_that_board_with_that_name(self) -> None:
        workspace_id, board_id, (_, doing, _) = new_board()

        task = create_task.execute(
            workspace_id,
            ColumnName("doing"),
            TaskData(title="A"),
            actor=a_person(),
            board_id=board_id,
        )

        assert Task.objects.get(pk=task.pk).column_id == doing

    def test_a_parent_gives_the_board(self) -> None:
        parent = TaskFactory.create(title="K54")
        done = ColumnFactory.create(board=parent.column.board, name="Done")

        task = create_task.execute(
            parent.column.board.workspace_id,
            ColumnName("DONE"),
            TaskData(title="K54.1"),
            actor=a_person(),
            parent_id=parent.pk,
        )

        persisted = Task.objects.get(pk=task.pk)
        assert (persisted.column_id, persisted.parent_id) == (done.pk, parent.pk)

    def test_a_name_needs_a_board_or_a_parent(self) -> None:
        workspace_id, _, _ = new_board()

        with pytest.raises(
            ColumnNameNeedsBoard, match=r"^column_name needs board_id or parent_id\.$"
        ):
            create_task.execute(
                workspace_id, ColumnName("Doing"), TaskData(title="A"), actor=a_person()
            )

        assert not Task.objects.exists()

    @pytest.mark.parametrize("column", ["id", None])
    def test_a_board_is_only_used_with_a_name(self, column: str | None) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        parent = TaskFactory.create(column=Column.objects.get(pk=todo))

        with pytest.raises(
            BoardIdWithoutColumnName, match=r"^board_id is only used with column_name\.$"
        ):
            create_task.execute(
                workspace_id,
                todo if column else None,
                TaskData(title="A"),
                actor=a_person(),
                board_id=board_id,
                parent_id=parent.pk,
            )

        assert list(Task.objects.values_list("pk", flat=True)) == [parent.pk]

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        _, board_id, _ = new_board()

        with pytest.raises(BoardNotFound):
            create_task.execute(
                WorkspaceFactory.create().id,
                ColumnName("Doing"),
                TaskData(title="A"),
                actor=a_person(),
                board_id=board_id,
            )

        assert not Task.objects.exists()

    def test_an_unknown_name_lists_the_columns_and_keeps_the_event_id(self) -> None:
        workspace_id, board_id, (todo, doing, done) = new_board()
        event = agent_event(AgentFactory.create(workspace_id=workspace_id).id, "evt-1")

        with pytest.raises(ColumnNameNotFound) as raised:
            create_task.execute(
                workspace_id,
                ColumnName("Backlog"),
                TaskData(title="A"),
                event,
                actor=a_person(),
                board_id=board_id,
            )

        assert str(raised.value) == (
            f'Column "Backlog" not found on board "Dev". Columns: To do ({todo}), '
            f"Doing ({doing}), Done ({done})."
        )
        assert not Task.objects.exists()
        assert activity_count() == 0
        assert not ProcessedEvent.objects.exists()

    def test_replay_by_name_creates_one_task(self) -> None:
        workspace_id, board_id, (_, doing, _) = new_board()
        event = agent_event(AgentFactory.create(workspace_id=workspace_id).id, "evt-1")

        first, replay = (
            create_task.execute(
                workspace_id,
                ColumnName("Doing"),
                TaskData(title="A"),
                event,
                actor=a_person(),
                board_id=board_id,
            )
            for _ in range(2)
        )

        assert replay.pk == first.pk
        assert list(Task.objects.values_list("column_id", flat=True)) == [doing]

    def test_an_agent_of_another_board_does_not_see_its_column_names(self) -> None:
        workspace_id, board_id, _ = new_board()
        _, home_board_id, _ = new_board(workspace_id, name="Home")
        agent = AgentFactory.create(workspace_id=workspace_id, board_id=home_board_id)

        with pytest.raises(ActingAgentOnAnotherBoard):
            create_task.execute(
                workspace_id,
                ColumnName("Backlog"),
                TaskData(title="A"),
                actor=Actor.agent(agent.id),
                board_id=board_id,
            )

    def test_a_name_with_a_missing_parent_is_a_missing_parent(self) -> None:
        workspace_id, _, _ = new_board()

        with pytest.raises(ParentNotFound):
            create_task.execute(
                workspace_id,
                ColumnName("Doing"),
                TaskData(title="A"),
                actor=a_person(),
                parent_id=999_999,
            )

        assert not Task.objects.exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTaskKey:
    """K68: the server gives each new card its key."""

    def test_each_task_takes_the_boards_next_number(self) -> None:
        workspace_id, board_id, (todo, doing, _) = new_board(name="Kanban IA")

        keys = [
            create_task.execute(workspace_id, column, TaskData(title="A"), actor=a_person()).key
            for column in (todo, doing, todo)
        ]

        assert keys == ["K1", "K2", "K3"]
        assert [t.key for t in Task.objects.filter(board_id=board_id).order_by("pk")] == keys

    def test_two_boards_count_on_their_own(self) -> None:
        workspace_id, _, (kanban, *_) = new_board(name="Kanban IA")
        _, _, (security, *_) = new_board(workspace_id, name="Segurança")

        keys = [
            create_task.execute(workspace_id, column, TaskData(title="A"), actor=a_person()).key
            for column in (kanban, security, kanban)
        ]

        assert keys == ["K1", "S1", "K2"]

    def test_a_subtask_takes_its_parents_next_number_and_spends_none_of_the_board(self) -> None:
        workspace_id, _, (todo, *_) = new_board(name="Kanban IA")
        parent = create_task.execute(workspace_id, todo, TaskData(title="P"), actor=a_person())
        other = create_task.execute(workspace_id, todo, TaskData(title="O"), actor=a_person())

        children = [
            create_task.execute(
                workspace_id, None, TaskData(title=title), actor=a_person(), parent_id=pid
            ).key
            for title, pid in (("a", parent.pk), ("b", parent.pk), ("c", other.pk))
        ]
        after = create_task.execute(workspace_id, todo, TaskData(title="N"), actor=a_person())

        assert children == ["K1.1", "K1.2", "K2.1"]
        assert after.key == "K3"

    def test_replay_returns_the_same_key_and_spends_no_number(self) -> None:
        # Factory boards have the prefix "B".
        agent = AgentFactory.create()
        column = ColumnFactory.create(board=agent.board)
        event = agent_event(agent.id, "evt-key")
        first = create_task.execute(
            agent.workspace_id, column.id, TaskData(title="A"), event, actor=Actor.agent(agent.id)
        )

        again = create_task.execute(
            agent.workspace_id, column.id, TaskData(title="A"), event, actor=Actor.agent(agent.id)
        )
        next_one = create_task.execute(
            agent.workspace_id, column.id, TaskData(title="B"), actor=Actor.agent(agent.id)
        )

        assert (first.key, again.key, next_one.key) == ("B1", "B1", "B2")

    def test_replay_of_a_subtask_spends_no_child_number(self) -> None:
        agent = AgentFactory.create()
        column = ColumnFactory.create(board=agent.board)
        actor = Actor.agent(agent.id)
        parent = create_task.execute(
            agent.workspace_id, column.id, TaskData(title="P"), actor=actor
        )
        event = agent_event(agent.id, "evt-sub")
        for _ in range(2):
            create_task.execute(
                agent.workspace_id,
                None,
                TaskData(title="c"),
                event,
                actor=actor,
                parent_id=parent.pk,
            )

        second = create_task.execute(
            agent.workspace_id, None, TaskData(title="d"), actor=actor, parent_id=parent.pk
        )

        assert second.key == "B1.2"

    def test_a_failed_create_gives_its_number_back(self) -> None:
        workspace_id, _, (todo, *_) = new_board(name="Kanban IA")
        with pytest.raises(ParentNotFound):
            create_task.execute(
                workspace_id, todo, TaskData(title="A"), actor=a_person(), parent_id=999_999
            )

        task = create_task.execute(workspace_id, todo, TaskData(title="B"), actor=a_person())

        assert task.key == "K1"


def _create_in_thread(
    workspace_id: int,
    column_id: int,
    actor: Actor,
    hold: threading.Event | None = None,
) -> tuple[threading.Thread, dict[str, str]]:
    """Create a task in its own thread, so its own connection and
    transaction; with `hold`, keep that transaction open until it is set."""
    result: dict[str, str] = {}

    def run() -> None:
        try:
            with transaction.atomic():
                task = create_task.execute(
                    workspace_id, column_id, TaskData(title="A"), actor=actor
                )
                result["key"] = task.key
                if hold is not None:
                    hold.wait(timeout=10)
        finally:
            connections.close_all()

    thread = threading.Thread(target=run)
    thread.start()
    return thread, result


# transaction=True: each thread commits on its own connection.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestCreateTaskKeyConcurrency:
    def test_two_concurrent_creates_on_one_board_never_share_a_key(self) -> None:
        workspace_id, _, (todo, doing, _) = new_board(name="Kanban IA")
        actor = a_person()
        release = threading.Event()
        first, first_result = _create_in_thread(workspace_id, todo, actor, hold=release)
        _wait_for(lambda: "key" in first_result)

        # Another column: the two creates share only the board.
        second, second_result = _create_in_thread(workspace_id, doing, actor)
        second.join(timeout=0.5)
        waited = second.is_alive()
        release.set()
        first.join(timeout=10)
        second.join(timeout=10)

        assert waited, "the second create should wait for the first to commit"
        assert (first_result["key"], second_result["key"]) == ("K1", "K2")
        assert sorted(Task.objects.values_list("key", flat=True)) == ["K1", "K2"]


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def _board_tags(column: Column, actor: Actor, *names: str) -> list[int]:
    workspace_id, board_id = column.board.workspace_id, column.board_id
    return [create_tag.execute(workspace_id, board_id, n, "red", actor=actor).id for n in names]


def _assignments(task_id: int) -> list[tuple[int | None, int | None]]:
    rows = TaskAssignee.objects.filter(task_id=task_id).order_by("pk")
    return [(row.agent_id, row.person_id) for row in rows]


def _tag_ids(task_id: int) -> list[int]:
    return sorted(TaskTag.objects.filter(task_id=task_id).values_list("tag_id", flat=True))


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTaskWithAssigneeAndTags:
    """K178: one call does what create_task, assign_task and add_tag do."""

    def test_assigns_the_agent_and_attaches_the_tags_as_the_actor(self) -> None:
        column = ColumnFactory.create()
        dev = Actor.agent(AgentFactory.create(board=column.board, name="Dev").id)
        coder = AgentFactory.create(board=column.board, name="Coder")
        p0, ui = _board_tags(column, dev, "P0", "UI")

        task = create_task.execute(
            column.board.workspace_id,
            column.id,
            TaskData(title="Spec"),
            actor=dev,
            assignee=Actor.agent(coder.id),
            tag_ids=(ui, p0, ui),
        )

        assert _assignments(task.pk) == [(coder.id, None)]
        assert _tag_ids(task.pk) == sorted([p0, ui])
        assigned = {"assignee": {"kind": "agent", "id": coder.id, "name": "Coder"}}
        assert [(kind, actor, payload) for kind, actor, _, payload in timeline(task.pk)] == [
            ("created", dev, {"column": {"id": column.id, "name": column.name}}),
            ("assigned", dev, assigned),
        ]

    def test_assigns_a_person_of_the_workspace(self) -> None:
        column = ColumnFactory.create()
        ana = MembershipFactory.create(workspace=column.board.workspace).user_id

        task = create_task.execute(
            column.board.workspace_id,
            column.id,
            TaskData(title="Spec"),
            actor=a_person(),
            assignee=Actor.person(ana),
        )

        assert (_assignments(task.pk), _tag_ids(task.pk)) == ([(None, ana)], [])

    @pytest.mark.parametrize(
        ("broken", "error"),
        [
            ("person_outside", AssigneeNotInWorkspace),
            ("agent_of_another_board", AssigneeOnAnotherBoard),
            ("archived_agent", AgentArchived),
            ("tag_of_another_board", TagNotOnBoard),
            ("missing_tag", TagNotOnBoard),
        ],
    )
    def test_a_bad_assignee_or_tag_creates_nothing_and_keeps_the_event_id(
        self, broken: str, error: type[Exception]
    ) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        dev = Actor.agent(AgentFactory.create(board=column.board).id)
        event = agent_event(dev.id, "create-1")
        [tag] = _board_tags(column, dev, "P0")
        assignee, tag_ids = _broken_arguments(column, broken, tag)

        with pytest.raises(error):
            create_task.execute(
                workspace_id,
                column.id,
                TaskData(title="Spec"),
                event,
                actor=dev,
                assignee=assignee,
                tag_ids=tag_ids,
            )

        assert (Task.objects.count(), activity_count(), TaskTag.objects.count()) == (0, 0, 0)
        task = create_task.execute(
            workspace_id, column.id, TaskData(title="Spec"), event, actor=dev, tag_ids=(tag,)
        )
        assert _tag_ids(task.pk) == [tag]

    def test_the_twenty_first_tag_creates_nothing(self) -> None:
        column = ColumnFactory.create()
        dev = Actor.agent(AgentFactory.create(board=column.board).id)
        tags = _board_tags(column, dev, *(f"T{n}" for n in range(MAX_TAGS_PER_TASK + 1)))

        with pytest.raises(TaskTagLimit):
            create_task.execute(
                column.board.workspace_id,
                column.id,
                TaskData(title="Spec"),
                actor=dev,
                tag_ids=tags,
            )

        assert Task.objects.count() == 0

    def test_replay_create_task_with_assignee_and_tags(self) -> None:
        column = ColumnFactory.create()
        dev = Actor.agent(AgentFactory.create(board=column.board).id)
        coder = AgentFactory.create(board=column.board)
        tags = _board_tags(column, dev, "P0", "UI")
        event = agent_event(dev.id, "create-1")

        first, replay = (
            create_task.execute(
                column.board.workspace_id,
                column.id,
                TaskData(title="Spec"),
                event,
                actor=dev,
                assignee=Actor.agent(coder.id),
                tag_ids=tags,
            )
            for _ in range(2)
        )

        assert replay.pk == first.pk
        assert Task.objects.count() == 1
        assert _assignments(first.pk) == [(coder.id, None)]
        assert _tag_ids(first.pk) == sorted(tags)
        assert [entry[0] for entry in timeline(first.pk)] == ["created", "assigned"]


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTaskMentions:
    def test_records_the_mentions_of_the_description(self) -> None:
        column = ColumnFactory.create(name="Inbox")
        who = cast(column.board)
        description = f"{token(who.member)} asks {token(who.agent)}"

        task = create_task.execute(
            column.board.workspace_id,
            column.id,
            TaskData(title="Spec", description=description),
            actor=a_person(),
        )

        assert timeline(task.pk)[0][3] == {
            "column": {"id": column.id, "name": "Inbox"},
            "mentions_added": [who.member_json(), who.agent_json()],
        }

    @pytest.mark.parametrize("name", INVALID)
    def test_refuses_a_mention_of_someone_it_cannot_name(self, name: str) -> None:
        column = ColumnFactory.create()
        ref = cast(column.board).invalid(name)

        with pytest.raises(InvalidMention, match=rf"^Cannot mention {ref.kind}:{ref.id}: "):
            create_task.execute(
                column.board.workspace_id,
                column.id,
                TaskData(title="Spec", description=f"For {token(ref)}"),
                actor=a_person(),
            )

        assert (Task.objects.count(), activity_count()) == (0, 0)

    def test_replay_create_task_mentions_once(self) -> None:
        column = ColumnFactory.create()
        who = cast(column.board)
        event = agent_event(who.agent.id, "mention-task-1")
        data = TaskData(title="Spec", description=f"cc {token(who.member)}")

        first, replay = (
            create_task.execute(
                column.board.workspace_id, column.id, data, event, actor=Actor.agent(who.agent.id)
            )
            for _ in range(2)
        )

        assert replay.pk == first.pk
        [created] = timeline(first.pk)
        assert created[3]["mentions_added"] == [who.member_json()]


def _broken_arguments(column: Column, broken: str, tag: int) -> tuple[Actor | None, list[int]]:
    """The assignee and tag_ids of one bad call: everything else is valid."""
    workspace = column.board.workspace
    if broken == "person_outside":
        return Actor.person(a_person().id), []
    if broken == "agent_of_another_board":
        stranger = AgentFactory.create(board=BoardFactory.create(workspace=workspace))
        return Actor.agent(stranger.id), [tag]
    if broken == "archived_agent":
        gone = AgentFactory.create(board=column.board, archived_at=timezone.now())
        return Actor.agent(gone.id), [tag]
    if broken == "tag_of_another_board":
        elsewhere = ColumnFactory.create(board=BoardFactory.create(workspace=workspace))
        return None, [tag, *_board_tags(elsewhere, a_person(), "Q4")]
    return None, [tag, tag + 9999]
