from collections.abc import Callable

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound, ColumnNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks._field_filter_helpers import field_board
from apps.tasks._filter_helpers import FilterBoard, filter_board
from apps.tasks._subtask_helpers import a_family
from apps.tasks._tag_helpers import another_board, task_with_agent
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import (
    AgentNotOnBoard,
    InvalidFieldFilter,
    PersonNotInWorkspace,
    TagNotOnBoard,
)
from apps.tasks.domain.filters import TaskFilter
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskAssigneeFactory, TaskFactory
from apps.tasks.usecases import (
    add_tag,
    create_tag,
    create_task,
    list_tasks,
    list_tasks_page,
    move_task,
    set_task_parent,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListTasks:
    def test_returns_the_board_tasks_by_column_then_position(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        other = create_board.execute(workspace_id, BoardData(name="Dev"))
        todo, doing, _ = list_columns.execute(workspace_id, board.id)
        create_task.execute(workspace_id, doing.id, TaskData(title="Call Acme"), actor=a_person())
        create_task.execute(workspace_id, todo.id, TaskData(title="Lead A"), actor=a_person())
        create_task.execute(workspace_id, todo.id, TaskData(title="Lead B"), actor=a_person())
        other_todo = list_columns.execute(workspace_id, other.id)[0]
        create_task.execute(
            workspace_id, other_todo.id, TaskData(title="Not this board"), actor=a_person()
        )

        tasks = list_tasks.execute(workspace_id, board.id)

        assert [(t.column_id, t.title) for t in tasks] == [
            (todo.id, "Lead A"),
            (todo.id, "Lead B"),
            (doing.id, "Call Acme"),
        ]

    def test_filters_to_one_column_of_the_board(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        todo, doing, _ = list_columns.execute(workspace_id, board.id)
        create_task.execute(workspace_id, todo.id, TaskData(title="Lead A"), actor=a_person())
        create_task.execute(workspace_id, doing.id, TaskData(title="Call Acme"), actor=a_person())
        create_task.execute(workspace_id, doing.id, TaskData(title="Call Beta"), actor=a_person())

        tasks = list_tasks.execute(workspace_id, board.id, doing.id)

        assert [(t.column_id, t.title) for t in tasks] == [
            (doing.id, "Call Acme"),
            (doing.id, "Call Beta"),
        ]

    def test_rejects_a_column_of_another_board(self) -> None:
        # An empty list would read as "nothing to do there"; the agent asked
        # about a column this board does not have.
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        other = create_board.execute(workspace_id, BoardData(name="Dev"))
        other_todo = list_columns.execute(workspace_id, other.id)[0]
        create_task.execute(
            workspace_id, other_todo.id, TaskData(title="Not this board"), actor=a_person()
        )

        with pytest.raises(ColumnNotFound, match=r"^Column not found\.$"):
            list_tasks.execute(workspace_id, board.id, other_todo.id)

    def test_hides_the_tasks_of_another_workspace_board(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))

        with pytest.raises(BoardNotFound):
            list_tasks.execute(WorkspaceFactory.create().id, theirs.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestTopLevelOnly:
    def test_keeps_parents_and_standalone_tasks_and_leaves_subtasks_out(self) -> None:
        # K82: an agent summing up the features reads no subtask.
        family = a_family()
        family.subtask("Spec", family.doing)
        standalone = TaskFactory.create(title="Alone", key="K60", column=family.doing)

        everything = list_tasks.execute(family.workspace_id, family.board_id)
        top = list_tasks.execute(family.workspace_id, family.board_id, top_level_only=True)

        assert [t.title for t in everything] == ["K54", "Spec", "Alone"]
        assert [t.pk for t in top] == [family.parent.pk, standalone.pk]

    def test_in_one_column_too(self) -> None:
        family = a_family()
        family.subtask("Spec", family.doing)
        standalone = TaskFactory.create(title="Alone", key="K60", column=family.doing)

        top = list_tasks.execute(
            family.workspace_id, family.board_id, family.doing.pk, top_level_only=True
        )

        assert [t.pk for t in top] == [standalone.pk]


@pytest.mark.integration
@pytest.mark.django_db
class TestTagFilter:
    def test_keeps_tasks_with_any_of_the_tags_and_rejects_another_board(self) -> None:
        task, _agent, actor = task_with_agent()
        workspace_id = task.board.workspace_id
        both = TaskFactory.create(column=task.column, board=task.board)
        plain = TaskFactory.create(column=task.column, board=task.board)
        p0 = create_tag.execute(workspace_id, task.board_id, "P0", "red", actor=actor)
        p1 = create_tag.execute(workspace_id, task.board_id, "P1", "amber", actor=actor)
        add_tag.execute(workspace_id, task.id, p0.id, actor=actor)
        add_tag.execute(workspace_id, both.id, p0.id, actor=actor)
        add_tag.execute(workspace_id, both.id, p1.id, actor=actor)

        matched = list_tasks.execute(workspace_id, task.board_id, tag_ids=[p1.id, p0.id, p0.id])
        in_column = list_tasks.execute(workspace_id, task.board_id, task.column_id, tag_ids=[p0.id])
        page = list_tasks_page.execute(workspace_id, task.board_id, limit=1, tag_ids=[p0.id])

        assert [row.id for row in matched] == [task.id, both.id]
        assert [row.id for row in in_column] == [task.id, both.id]
        assert plain.id not in [row.id for row in matched]
        assert [row.id for row in page.tasks] == [task.id]
        assert page.has_more
        assert list_tasks.execute(workspace_id, task.board_id, tag_ids=[]) == list_tasks.execute(
            workspace_id, task.board_id
        )

        person_board = another_board(workspace_id)
        foreign = create_tag.execute(workspace_id, person_board.id, "Q4", "teal", actor=a_person())
        with pytest.raises(TagNotOnBoard, match=r"^tag_not_on_board$"):
            list_tasks.execute(workspace_id, task.board_id, tag_ids=[p0.id, foreign.id])


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskFilter:
    """K176: the filters an agent narrows the board with, in SQL."""

    @pytest.mark.parametrize(
        ("task_filter", "expected"),
        [
            (lambda b: TaskFilter(assignee_agent_id=b.dev), ("stalled", "working", "stopped")),
            (
                lambda b: TaskFilter(assignee_agent_id=b.dev, agent_status=AgentStatus.WORKING),
                ("stalled", "working"),
            ),
            (
                lambda b: TaskFilter(assignee_agent_id=b.reviewer, agent_status=AgentStatus.NONE),
                ("waiting",),
            ),
            (lambda b: TaskFilter(agent_status=AgentStatus.STOPPED), ("stopped",)),
            # Reviewer works on `stopped`: some agent of the task is enough.
            (
                lambda b: TaskFilter(agent_status=AgentStatus.WORKING),
                ("stalled", "working", "stopped"),
            ),
            # The person on `unassigned` is at "none" too, but is no agent.
            (lambda b: TaskFilter(agent_status=AgentStatus.NONE), ("waiting",)),
            (lambda b: TaskFilter(waiting=True), ("waiting",)),
            (lambda b: TaskFilter(waiting=False), ("stalled", "working", "stopped", "unassigned")),
            (lambda b: TaskFilter(stalled=True), ("stalled",)),
            (lambda b: TaskFilter(stalled=False), ("working", "stopped", "waiting", "unassigned")),
            # K203.4: a person's tasks, and text in the title in any case.
            (lambda b: TaskFilter(assignee_person_id=b.person), ("unassigned",)),
            (lambda b: TaskFilter(q="STOP"), ("stopped",)),
            (lambda b: TaskFilter(q="ing"), ("working", "waiting")),
        ],
    )
    def test_each_filter_keeps_only_its_tasks(
        self, task_filter: Callable[[FilterBoard], TaskFilter], expected: tuple[str, ...]
    ) -> None:
        board = filter_board()

        tasks = list_tasks.execute(
            board.workspace_id, board.board_id, task_filter=task_filter(board)
        )
        in_column = list_tasks.execute(
            board.workspace_id, board.board_id, board.column_ids[0], task_filter=task_filter(board)
        )

        assert [task.id for task in tasks] == [getattr(board, name) for name in expected]
        assert [task.id for task in in_column] == [task.id for task in tasks]

    def test_a_working_task_with_no_timeline_entry_is_not_stalled(self) -> None:
        # Domain's is_stalled: no entry, nothing to be quiet since.
        board = filter_board()
        silent = TaskFactory.create(
            column_id=board.column_ids[0], board_id=board.board_id, position=99
        )
        TaskAssigneeFactory.create(task=silent, agent_id=board.dev, agent_status="working")

        stalled = list_tasks.execute(
            board.workspace_id, board.board_id, task_filter=TaskFilter(stalled=True)
        )
        not_stalled = list_tasks.execute(
            board.workspace_id, board.board_id, task_filter=TaskFilter(stalled=False)
        )

        assert [task.id for task in stalled] == [board.stalled]
        assert silent.id in [task.id for task in not_stalled]

    def test_filters_combine_with_and_and_with_tags_and_top_level_only(self) -> None:
        board = filter_board()
        dev = Actor.agent(board.dev)
        tag = create_tag.execute(board.workspace_id, board.board_id, "P0", "red", actor=dev)
        for task_id in (board.stalled, board.working, board.stopped):
            add_tag.execute(board.workspace_id, task_id, tag.id, actor=dev)
        set_task_parent.execute(board.workspace_id, board.working, board.unassigned, actor=dev)
        mine = TaskFilter(assignee_agent_id=board.dev, agent_status=AgentStatus.WORKING)

        with_subtasks = list_tasks.execute(
            board.workspace_id, board.board_id, tag_ids=[tag.id], task_filter=mine
        )
        tagged = list_tasks.execute(
            board.workspace_id,
            board.board_id,
            top_level_only=True,
            tag_ids=[tag.id],
            task_filter=mine,
        )
        quiet = list_tasks.execute(
            board.workspace_id,
            board.board_id,
            task_filter=TaskFilter(assignee_agent_id=board.dev, stalled=False, waiting=False),
        )

        assert [task.id for task in with_subtasks] == [board.stalled, board.working]
        assert [task.id for task in tagged] == [board.stalled]
        assert [task.id for task in quiet] == [board.working, board.stopped]

    def test_an_agent_of_another_board_is_refused_and_an_archived_one_accepted(self) -> None:
        board = filter_board()
        other = another_board(board.workspace_id)
        stranger = AgentFactory.create(workspace_id=board.workspace_id, board_id=other.id).id
        elsewhere = AgentFactory.create().id
        # Archiving unassigns the agent from its open tasks, not the done ones.
        move_task.execute(
            board.workspace_id, board.working, board.column_ids[2], 0, actor=a_person()
        )
        archive_agent.execute(board.workspace_id, board.dev, actor=a_person())

        archived = list_tasks.execute(
            board.workspace_id, board.board_id, task_filter=TaskFilter(assignee_agent_id=board.dev)
        )

        assert [task.id for task in archived] == [board.working]
        for agent_id in (stranger, elsewhere, 999_999):
            with pytest.raises(AgentNotOnBoard, match=rf"^Agent {agent_id} is not on board "):
                list_tasks.execute(
                    board.workspace_id,
                    board.board_id,
                    task_filter=TaskFilter(assignee_agent_id=agent_id),
                )


@pytest.mark.integration
@pytest.mark.django_db
class TestPersonAndTextFilter:
    """K203.4: assignee_person_id and q."""

    def test_q_reads_the_description_only_when_asked_and_combines_with_the_others(self) -> None:
        board = filter_board()
        described = create_task.execute(
            board.workspace_id,
            board.column_ids[0],
            TaskData(title="Retry", description="When the WEBHOOK fails"),
            actor=a_person(),
        ).id
        title_only = TaskFilter(q="webhook")
        with_description = TaskFilter(q="webhook", q_in_description=True)

        assert list_tasks.execute(board.workspace_id, board.board_id, task_filter=title_only) == []
        assert [
            task.id
            for task in list_tasks.execute(
                board.workspace_id, board.board_id, task_filter=with_description
            )
        ] == [described]
        mine = TaskFilter(assignee_agent_id=board.dev, q="ing")
        assert [
            task.id
            for task in list_tasks.execute(board.workspace_id, board.board_id, task_filter=mine)
        ] == [board.working]

    def test_a_person_of_another_workspace_is_refused(self) -> None:
        board = filter_board()
        stranger = a_person().id

        for person_id in (stranger, 999_999):
            with pytest.raises(
                PersonNotInWorkspace, match=rf"^Person {person_id} is not in this workspace\.$"
            ):
                list_tasks.execute(
                    board.workspace_id,
                    board.board_id,
                    task_filter=TaskFilter(assignee_person_id=person_id),
                )


@pytest.mark.integration
@pytest.mark.django_db
class TestFieldFilter:
    def test_fields_and_together_and_with_the_other_filters(self) -> None:
        board = field_board()

        def ids(field_filter: dict[str, object], column_id: int | None = None) -> list[int]:
            tasks = list_tasks.execute(
                board.workspace_id, board.board_id, column_id, field_filter=field_filter
            )
            return [task.id for task in tasks]

        assert ids({"risk": {"in": ["high", "low"]}, "estimate": {"min": 10}}) == [board.high]
        assert ids({"pr": {"is": "empty"}}) == [
            board.low,
            board.blank,
            board.archived_field,
        ]
        assert ids({"pr": {"is": "empty"}}, board.column_ids[1]) == []
        assert ids({}) == [board.high, board.low, board.blank, board.archived_field]

    @pytest.mark.parametrize("raw", [{"old": {"is": "set"}}, {"risk": {"has": "x"}}])
    def test_a_bad_field_filter_is_refused(self, raw: dict[str, object]) -> None:
        board = field_board()
        with pytest.raises(InvalidFieldFilter):
            list_tasks.execute(board.workspace_id, board.board_id, field_filter=raw)
