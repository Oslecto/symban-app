import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.mcp._mcp_helpers import FakeAgent, FakeDomainError, FakeTask
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import list_tasks
from apps.mcp.tools.base import JSONObject, ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks._field_filter_helpers import field_board
from apps.tasks._filter_helpers import filter_board, more_stalled
from apps.tasks._stalled_helpers import newest_entry_at, quiet_for
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.cards import CardAssignee, agent_assignee
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.filters import NO_FILTER, TaskFilter
from apps.tasks.domain.stalled import TaskActivity
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.domain.subtasks import Progress
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import (
    add_tag,
    archive_task,
    assign_task,
    create_tag,
    create_task,
    move_task,
    set_agent_status,
    set_task_dependencies,
    update_task,
)
from apps.workspaces.factories import WorkspaceFactory, a_person

TASKS = {
    # (workspace_id, board_id) -> tasks of that board
    (3, 1): [
        FakeTask(id=10, title="Spec", column_id=100, position=0, key="K10"),
        FakeTask(id=11, title="Build", column_id=101, position=0, key="K11"),
    ],
}


def fake_list_tasks(
    workspace_id: int,
    board_id: int,
    column_id: int | None,
    *,
    include_archived: bool,
    top_level_only: bool = False,
    tag_ids: Sequence[int] | None = None,
    task_filter: TaskFilter = NO_FILTER,
    field_filter: Mapping[str, object] | None = None,
) -> list[FakeTask]:
    if (workspace_id, board_id) not in TASKS:
        raise FakeDomainError("Board not found.")
    tasks = TASKS[(workspace_id, board_id)]
    return [task for task in tasks if column_id is None or task.column_id == column_id]


def fake_list_progress(workspace_id: int, board_id: int) -> dict[int, Progress]:
    return {10: Progress(done=1, total=2, waiting=0)}


@dataclass(frozen=True)
class FakePage:
    tasks: list[FakeTask]
    next_cursor: str | None

    @property
    def has_more(self) -> bool:
        return self.next_cursor is not None


def fake_list_tasks_page(
    workspace_id: int,
    board_id: int,
    column_id: int | None,
    *,
    include_archived: bool,
    top_level_only: bool,
    compact: bool,
    limit: int | None,
    cursor: str | None,
    tag_ids: Sequence[int] | None = None,
    task_filter: TaskFilter = NO_FILTER,
    field_filter: Mapping[str, object] | None = None,
) -> FakePage:
    """Pages of one task; the cursor is the index of the next one."""
    tasks = fake_list_tasks(workspace_id, board_id, column_id, include_archived=include_archived)
    start = 0 if cursor is None else int(cursor)
    more = start + 1 < len(tasks)
    return FakePage(tasks[start : start + 1], str(start + 1) if more else None)


QUIET_SINCE = datetime(2026, 11, 6, 14, 5, 12, tzinfo=UTC)


def fake_list_activity(workspace_id: int, board_id: int) -> dict[int, TaskActivity]:
    return {10: TaskActivity(last_activity_at=QUIET_SINCE, stalled=True)}


def fake_list_assignees(workspace_id: int, board_id: int) -> dict[int, tuple[CardAssignee, ...]]:
    return {10: (agent_assignee(2, "Dev", "indigo", AgentStatus.WORKING, QUIET_SINCE),)}


def fake_list_blocked_by(workspace_id: int, board_id: int) -> dict[int, tuple[str, ...]]:
    return {10: ("K11",)}


def fake_list_fields(workspace_id: int, board_id: int) -> dict[int, JSONObject]:
    return {}


DEV_WORKING = {"kind": "agent", "id": 2, "name": "Dev", "status": "working"}

TOOL = list_tasks.build(
    fake_list_tasks,
    fake_list_tasks_page,
    fake_list_progress,
    fake_list_activity,
    fake_list_assignees,
    fake_list_blocked_by,
    fake_list_fields,
    (FakeDomainError,),
)


@pytest.mark.unit
class TestListTasks:
    def test_lists_the_tasks_of_a_board_of_the_agent_workspace(self) -> None:
        result = TOOL.handler(FakeAgent(workspace_id=3), {"board_id": 1})

        assert [task["id"] for task in result["tasks"]] == [10, 11]
        assert result["tasks"][0] == {
            "id": 10,
            "key": "K10",
            "title": "Spec",
            "description": "",
            "column_id": 100,
            "position": 0,
            "archived": False,
            "parent_id": None,
            "progress": {"done": 1, "total": 2, "waiting": 0},
            "last_activity_at": "2026-11-06T14:05:12+00:00",
            "stalled": True,
            "tags": [],
            "assignees": [DEV_WORKING],
            "blocked_by": ["K11"],
        }
        assert result["tasks"][1]["assignees"] == []
        # K212.3: only a blocked task carries blocked_by.
        assert "blocked_by" not in result["tasks"][1]

    def test_filters_by_column(self) -> None:
        result = TOOL.handler(FakeAgent(workspace_id=3), {"board_id": 1, "column_id": 101})

        assert [task["id"] for task in result["tasks"]] == [11]

    def test_scopes_the_board_to_the_agent_workspace(self) -> None:
        # Board 1 exists, but in workspace 3: another workspace's agent
        # gets the same error as for a board that does not exist.
        with pytest.raises(ToolError, match=r"^Board not found\.$"):
            TOOL.handler(FakeAgent(workspace_id=4), {"board_id": 1})

    def test_a_limit_or_a_cursor_answers_a_page_with_its_cursor(self) -> None:
        agent = FakeAgent(workspace_id=3)

        first = TOOL.handler(agent, {"board_id": 1, "limit": 1})
        second = TOOL.handler(agent, {"board_id": 1, "cursor": first["next_cursor"]})

        assert ([t["id"] for t in first["tasks"]], first["next_cursor"], first["has_more"]) == (
            [10],
            "1",
            True,
        )
        assert ([t["id"] for t in second["tasks"]], second["next_cursor"]) == ([11], None)
        assert second["has_more"] is False

    def test_compact_reads_no_progress(self) -> None:
        def no_progress(workspace_id: int, board_id: int) -> dict[int, Progress]:
            raise AssertionError("compact must not read progress")

        tool = list_tasks.build(
            fake_list_tasks,
            fake_list_tasks_page,
            no_progress,
            fake_list_activity,
            fake_list_assignees,
            fake_list_blocked_by,
            fake_list_fields,
            (FakeDomainError,),
        )

        result = tool.handler(FakeAgent(workspace_id=3), {"board_id": 1, "compact": True})

        assert result["tasks"][0] == {
            "id": 10,
            "key": "K10",
            "title": "Spec",
            "column_id": 100,
            "position": 0,
            "archived": False,
            "parent_id": None,
            # K70: compact keeps the last activity, what an orchestrator polls.
            "last_activity_at": "2026-11-06T14:05:12+00:00",
            "stalled": True,
            "tags": [],
            "assignees": [DEV_WORKING],
            "blocked_by": ["K11"],
        }

    def test_requires_a_board(self) -> None:
        with pytest.raises(InvalidArguments, match="'board_id' is required"):
            validate_arguments(TOOL.input_schema, {})


@pytest.mark.integration
@pytest.mark.django_db
class TestListTasksOnTheRealUseCase:
    def test_lists_the_board_tasks_by_column_then_position(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo, doing, _ = list_columns.execute(workspace.id, board.id)
        draft = TaskFactory.create(column=doing, title="Draft", description="v1", position=0)
        call = TaskFactory.create(column=todo, title="Call Acme", position=0)

        result = list_tasks.TOOL.handler(
            FakeAgent(workspace_id=workspace.id), {"board_id": board.id}
        )

        assert result == {
            "tasks": [
                {
                    "id": call.pk,
                    "key": call.key,
                    "title": "Call Acme",
                    "description": "",
                    "column_id": todo.pk,
                    "position": 0,
                    "archived": False,
                    "parent_id": None,
                    "progress": None,
                    "last_activity_at": None,
                    "stalled": False,
                    "tags": [],
                    "assignees": [],
                },
                {
                    "id": draft.pk,
                    "key": draft.key,
                    "title": "Draft",
                    "description": "v1",
                    "column_id": doing.pk,
                    "position": 0,
                    "archived": False,
                    "parent_id": None,
                    "progress": None,
                    "last_activity_at": None,
                    "stalled": False,
                    "tags": [],
                    "assignees": [],
                },
            ]
        }

    def test_filters_by_column(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo, doing, _ = list_columns.execute(workspace.id, board.id)
        TaskFactory.create(column=todo, position=0)
        draft = TaskFactory.create(column=doing, position=0)
        agent = FakeAgent(workspace_id=workspace.id)

        result = list_tasks.TOOL.handler(agent, {"board_id": board.id, "column_id": doing.pk})

        assert [task["id"] for task in result["tasks"]] == [draft.pk]

    def test_rejects_a_column_of_another_board(self) -> None:
        workspace = WorkspaceFactory.create()
        sales = create_board.execute(workspace.id, BoardData(name="Sales"))
        hiring = create_board.execute(workspace.id, BoardData(name="Hiring"))
        hiring_todo = list_columns.execute(workspace.id, hiring.id)[0]
        agent = FakeAgent(workspace_id=workspace.id)

        with pytest.raises(ToolError, match=r"^Column not found\.$"):
            list_tasks.TOOL.handler(agent, {"board_id": sales.id, "column_id": hiring_todo.pk})

    def test_hides_a_board_of_another_workspace(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        agent = FakeAgent(workspace_id=WorkspaceFactory.create().id)

        with pytest.raises(ToolError, match=rf"^Board {theirs.id} not found in this workspace\.$"):
            list_tasks.TOOL.handler(agent, {"board_id": theirs.id})

    def test_is_registered(self) -> None:
        assert TOOLS["list_tasks"] is list_tasks.TOOL


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtasks:
    def test_each_task_names_its_parent_and_parents_carry_progress(self) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.doing)
        filed = family.subtask("K54.2", family.done, archived=True)

        result = list_tasks.TOOL.handler(
            FakeAgent(workspace_id=family.workspace_id),
            {"board_id": family.board_id, "include_archived": True},
        )

        tasks = {task["id"]: task for task in result["tasks"]}
        assert tasks[family.parent.pk]["progress"] == {"done": 1, "total": 2, "waiting": 0}
        assert tasks[family.parent.pk]["parent_id"] is None
        assert (tasks[child.pk]["parent_id"], tasks[child.pk]["progress"]) == (
            family.parent.pk,
            None,
        )
        assert tasks[filed.pk]["parent_id"] == family.parent.pk

    def test_progress_is_the_same_when_filtered_by_column(self) -> None:
        family = a_family()
        family.subtask("K54.1", family.done)

        result = list_tasks.TOOL.handler(
            FakeAgent(workspace_id=family.workspace_id),
            {"board_id": family.board_id, "column_id": family.todo.pk},
        )

        [parent] = result["tasks"]
        assert parent["progress"] == {"done": 1, "total": 1, "waiting": 0}

    def test_top_level_only_lists_the_features_with_their_progress(self) -> None:
        # K82: the agent sums up the features without reading the subtasks.
        family = a_family()
        family.subtask("K54.1", family.done)
        family.subtask("K54.2", family.doing)
        alone = TaskFactory.create(title="Alone", key="K60", column=family.doing)

        result = list_tasks.TOOL.handler(
            FakeAgent(workspace_id=family.workspace_id),
            {"board_id": family.board_id, "top_level_only": True},
        )

        assert [(t["id"], t["progress"]) for t in result["tasks"]] == [
            (family.parent.pk, {"done": 1, "total": 2, "waiting": 0}),
            (alone.pk, None),
        ]

    def test_top_level_only_pages_too(self) -> None:
        family = a_family()
        family.subtask("K54.1", family.todo)
        alone = TaskFactory.create(title="Alone", key="K60", column=family.doing)
        agent = FakeAgent(workspace_id=family.workspace_id)
        arguments = {"board_id": family.board_id, "top_level_only": True, "limit": 1}

        first = list_tasks.TOOL.handler(agent, arguments)
        second = list_tasks.TOOL.handler(agent, {**arguments, "cursor": first["next_cursor"]})

        assert [t["id"] for t in first["tasks"] + second["tasks"]] == [family.parent.pk, alone.pk]
        assert second["has_more"] is False

    def test_top_level_only_is_a_boolean(self) -> None:
        with pytest.raises(InvalidArguments):
            validate_arguments(
                list_tasks.TOOL.input_schema, {"board_id": 1, "top_level_only": "yes"}
            )


def board_with_tasks(count: int, description: str = "") -> tuple[int, int, list[int]]:
    """A board of the default template with `count` tasks in its first
    column: (workspace id, board id, task ids in creation order)."""
    workspace = WorkspaceFactory.create()
    board = create_board.execute(workspace.id, BoardData(name="Sales"))
    todo = list_columns.execute(workspace.id, board.id)[0]
    ids = [
        TaskFactory.create(column=todo, title=f"Task {n}", description=description, position=n).pk
        for n in range(count)
    ]
    return workspace.id, board.id, ids


@pytest.mark.integration
@pytest.mark.django_db
class TestCompactAndPages:
    """K69: compact tasks and pages by id, for agents reading big boards."""

    def test_compact_tasks_leave_out_the_description_and_progress_in_the_usual_order(
        self,
    ) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.doing)

        result = list_tasks.TOOL.handler(
            FakeAgent(workspace_id=family.workspace_id),
            {"board_id": family.board_id, "compact": True},
        )

        assert result == {
            "tasks": [
                {
                    "id": family.parent.pk,
                    "key": family.parent.key,
                    "title": family.parent.title,
                    "column_id": family.todo.pk,
                    "position": family.parent.position,
                    "archived": False,
                    "parent_id": None,
                    "last_activity_at": None,
                    "stalled": False,
                    "tags": [],
                    "assignees": [],
                },
                {
                    "id": child.pk,
                    "key": child.key,
                    "title": "K54.1",
                    "column_id": family.doing.pk,
                    "position": child.position,
                    "archived": False,
                    "parent_id": family.parent.pk,
                    "last_activity_at": None,
                    "stalled": False,
                    "tags": [],
                    "assignees": [],
                },
            ]
        }

    def test_pages_read_every_task_once_by_id(self) -> None:
        workspace_id, board_id, ids = board_with_tasks(5)
        agent = FakeAgent(workspace_id=workspace_id)
        arguments = {"board_id": board_id, "limit": 2}

        pages = [list_tasks.TOOL.handler(agent, arguments)]
        while pages[-1]["has_more"]:
            pages.append(
                list_tasks.TOOL.handler(agent, {**arguments, "cursor": pages[-1]["next_cursor"]})
            )

        assert [[task["id"] for task in page["tasks"]] for page in pages] == [
            ids[:2],
            ids[2:4],
            ids[4:],
        ]
        assert (pages[-1]["next_cursor"], pages[-1]["has_more"]) == (None, False)
        assert pages[0]["tasks"][0] == {
            "id": ids[0],
            "key": pages[0]["tasks"][0]["key"],
            "title": "Task 0",
            "description": "",
            "column_id": pages[0]["tasks"][0]["column_id"],
            "position": 0,
            "archived": False,
            "parent_id": None,
            "progress": None,
            "last_activity_at": None,
            "stalled": False,
            "tags": [],
            "assignees": [],
        }

    def test_a_task_moved_between_two_pages_is_neither_lost_nor_repeated(self) -> None:
        workspace_id, board_id, ids = board_with_tasks(4)
        agent = FakeAgent(workspace_id=workspace_id)
        first = list_tasks.TOOL.handler(agent, {"board_id": board_id, "limit": 2})
        doing = list_columns.execute(workspace_id, board_id)[1]
        # Another agent moves an unread task to the top of the board.
        move_task.execute(workspace_id, ids[3], doing.id, 0, actor=a_person())
        move_task.execute(workspace_id, ids[3], first["tasks"][0]["column_id"], 0, actor=a_person())

        second = list_tasks.TOOL.handler(
            agent, {"board_id": board_id, "limit": 2, "cursor": first["next_cursor"]}
        )

        assert [task["id"] for task in first["tasks"] + second["tasks"]] == ids

    def test_a_compact_page_of_a_big_board_stays_small(self) -> None:
        workspace_id, board_id, _ = board_with_tasks(120, description="x" * 2000)

        result = list_tasks.TOOL.handler(
            FakeAgent(workspace_id=workspace_id),
            {"board_id": board_id, "compact": True, "limit": 100},
        )

        assert len(result["tasks"]) == 100
        # K70 added last_activity_at and stalled to each compact task (about
        # 60 characters with a timestamp), so the budget went from 15 000.
        assert len(json.dumps(result)) < 20_000

    def test_a_page_of_one_task_and_of_a_hundred_take_the_same_queries(self) -> None:
        workspace_id, board_id, _ = board_with_tasks(100)
        agent = FakeAgent(workspace_id=workspace_id)

        counts = []
        for compact in (False, True):
            for limit in (1, 100):
                with CaptureQueriesContext(connection) as queries:
                    list_tasks.TOOL.handler(
                        agent, {"board_id": board_id, "compact": compact, "limit": limit}
                    )
                counts.append(len(queries))

        assert counts[0] == counts[1]
        assert counts[2] == counts[3]

    @pytest.mark.parametrize("cursor", ["garbage", "e30"])
    def test_a_malformed_cursor_is_a_tool_error(self, cursor: str) -> None:
        workspace_id, board_id, _ = board_with_tasks(1)

        with pytest.raises(ToolError, match=r"^Invalid cursor\.$"):
            list_tasks.TOOL.handler(
                FakeAgent(workspace_id=workspace_id), {"board_id": board_id, "cursor": cursor}
            )

    def test_a_cursor_needs_the_same_filters(self) -> None:
        workspace_id, board_id, _ = board_with_tasks(2)
        agent = FakeAgent(workspace_id=workspace_id)
        cursor = list_tasks.TOOL.handler(agent, {"board_id": board_id, "limit": 1})["next_cursor"]

        with pytest.raises(ToolError, match=r"^Invalid cursor\.$"):
            list_tasks.TOOL.handler(
                agent, {"board_id": board_id, "compact": True, "cursor": cursor}
            )

    @pytest.mark.parametrize(("limit", "message"), [(0, "at least 1"), (201, "at most 200")])
    def test_the_limit_is_1_to_200(self, limit: int, message: str) -> None:
        with pytest.raises(InvalidArguments, match=f"'limit' must be {message}"):
            validate_arguments(list_tasks.TOOL.input_schema, {"board_id": 1, "limit": limit})


@pytest.mark.integration
@pytest.mark.django_db
class TestStalled:
    """K70: last_activity_at and stalled on every task, archived ones too."""

    def test_a_working_agent_on_a_quiet_task_is_stalled(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Dev"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        agent = Actor.agent(AgentFactory.create(board=board).id)
        quiet = create_task.execute(workspace.id, todo.id, TaskData(title="K62"), actor=agent)
        busy = create_task.execute(workspace.id, todo.id, TaskData(title="K63"), actor=agent)
        for task in (quiet, busy):
            assign_task.execute(workspace.id, task.id, agent, actor=agent)
            set_agent_status.execute(agent, task.id, AgentStatus.WORKING)
        archive_task.execute(workspace.id, quiet.id, actor=agent)
        quiet_since = quiet_for(quiet.id, timedelta(minutes=31))

        result = list_tasks.TOOL.handler(
            FakeAgent(workspace_id=workspace.id),
            {"board_id": board.id, "include_archived": True},
        )

        assert [(t["id"], t["last_activity_at"], t["stalled"]) for t in result["tasks"]] == [
            (busy.id, newest_entry_at(busy.id).isoformat(), False),
            (quiet.id, quiet_since.isoformat(), True),
        ]

    def test_compact_tasks_say_it_too(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Dev"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        agent = Actor.agent(AgentFactory.create(board=board).id)
        task = create_task.execute(workspace.id, todo.id, TaskData(title="K62"), actor=agent)
        assign_task.execute(workspace.id, task.id, agent, actor=agent)
        set_agent_status.execute(agent, task.id, AgentStatus.WORKING)
        quiet_since = quiet_for(task.id, timedelta(minutes=31))

        result = list_tasks.TOOL.handler(
            FakeAgent(workspace_id=workspace.id),
            {"board_id": board.id, "compact": True, "limit": 10},
        )

        [compact] = result["tasks"]
        assert (compact["last_activity_at"], compact["stalled"]) == (quiet_since.isoformat(), True)
        assert "description" not in compact
        assert "tags" in compact


@pytest.mark.integration
@pytest.mark.django_db
class TestTagFilter:
    def test_or_filter_rejects_another_boards_tag_and_lists_matches_once(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Bugs"))
        other = create_board.execute(workspace.id, BoardData(name="Product"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        agent = AgentFactory.create(board=board)
        actor = Actor.agent(agent.id)
        caller = FakeAgent(id=agent.id, name=agent.name, workspace_id=workspace.id)
        first = TaskFactory.create(column=todo, title="Crash", position=0)
        second = TaskFactory.create(column=todo, title="Leak", position=1)
        third = TaskFactory.create(column=todo, title="Typo", position=2)
        p0 = create_tag.execute(workspace.id, board.id, "P0", "red", actor=actor)
        p1 = create_tag.execute(workspace.id, board.id, "P1", "amber", actor=actor)
        add_tag.execute(workspace.id, first.id, p0.id, actor=actor)
        add_tag.execute(workspace.id, second.id, p0.id, actor=actor)
        add_tag.execute(workspace.id, second.id, p1.id, actor=actor)
        foreign = create_tag.execute(workspace.id, other.id, "Q4", "teal", actor=a_person())

        result = list_tasks.TOOL.handler(caller, {"board_id": board.id, "tag_ids": [p1.id, p0.id]})
        paged = list_tasks.TOOL.handler(
            caller, {"board_id": board.id, "tag_ids": [p0.id], "limit": 1}
        )

        assert [task["title"] for task in result["tasks"]] == ["Crash", "Leak"]
        assert result["tasks"][1]["tags"] == [
            {"id": p0.id, "name": "P0", "color": "red"},
            {"id": p1.id, "name": "P1", "color": "amber"},
        ]
        assert third.title not in [task["title"] for task in result["tasks"]]
        assert [task["id"] for task in paged["tasks"]] == [first.id]
        assert paged["has_more"] is True
        with pytest.raises(ToolError, match=r"^tag_not_on_board$"):
            list_tasks.TOOL.handler(caller, {"board_id": board.id, "tag_ids": [foreign.id]})

    def test_tags_are_loaded_for_the_whole_page_in_one_query(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Bugs"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        agent = AgentFactory.create(board=board)
        actor = Actor.agent(agent.id)
        caller = FakeAgent(id=agent.id, name=agent.name, workspace_id=workspace.id)
        tag = create_tag.execute(workspace.id, board.id, "P0", "red", actor=actor)
        for number in range(8):
            task = TaskFactory.create(column=todo, title=f"T{number}", position=number)
            add_tag.execute(workspace.id, task.id, tag.id, actor=actor)

        counts = []
        for limit in (1, 8):
            with CaptureQueriesContext(connection) as queries:
                list_tasks.TOOL.handler(
                    caller, {"board_id": board.id, "limit": limit, "compact": True}
                )
            counts.append(len(queries))

        assert counts[0] == counts[1]


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskFilterArguments:
    """K176: assignee_agent_id, agent_status, waiting and stalled."""

    def test_each_argument_narrows_the_board_paged_or_not(self) -> None:
        board = filter_board()
        caller = FakeAgent(id=board.dev, workspace_id=board.workspace_id)

        def ids(**arguments: object) -> list[int]:
            result = list_tasks.TOOL.handler(caller, {"board_id": board.board_id, **arguments})
            return [task["id"] for task in result["tasks"]]

        assert ids(assignee_agent_id=board.dev, agent_status="working") == [
            board.stalled,
            board.working,
        ]
        assert ids(agent_status="none", compact=True, limit=10) == [board.waiting]
        assert ids(waiting=True) == [board.waiting]
        assert ids(stalled=True, limit=10) == [board.stalled]
        assert ids(stalled=False, waiting=False, assignee_agent_id=board.reviewer) == [
            board.stopped
        ]

    def test_an_agent_of_another_board_is_a_tool_error(self) -> None:
        board = filter_board()
        stranger = AgentFactory.create().id

        with pytest.raises(
            ToolError, match=rf"^Agent {stranger} is not on board {board.board_id}\.$"
        ):
            list_tasks.TOOL.handler(
                FakeAgent(workspace_id=board.workspace_id),
                {"board_id": board.board_id, "assignee_agent_id": stranger, "limit": 5},
            )

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"agent_status": "waiting"}, "'agent_status' must be one of"),
            ({"waiting": "yes"}, "'waiting' must be a boolean"),
            ({"stalled": 1}, "'stalled' must be a boolean"),
            ({"assignee_agent_id": 0}, "'assignee_agent_id' must be at least 1"),
            ({"assignee_person_id": 0}, "'assignee_person_id' must be at least 1"),
            ({"q": ""}, "'q' must have at least 1 character"),
        ],
    )
    def test_the_schema_checks_the_arguments(self, arguments: JSONObject, message: str) -> None:
        with pytest.raises(InvalidArguments, match=message):
            validate_arguments(list_tasks.TOOL.input_schema, {"board_id": 1, **arguments})


@pytest.mark.integration
@pytest.mark.django_db
class TestAssigneesAndSearch:
    """K203.4: who is on each task, assignee_person_id and q."""

    def test_each_task_names_its_assignees_compact_or_not(self) -> None:
        board = filter_board()
        nobody = create_task.execute(
            board.workspace_id, board.column_ids[0], TaskData(title="Nobody"), actor=a_person()
        ).id
        caller = FakeAgent(workspace_id=board.workspace_id)

        for arguments in ({}, {"compact": True}, {"compact": True, "limit": 10}):
            result = list_tasks.TOOL.handler(caller, {"board_id": board.board_id, **arguments})
            assignees = {task["id"]: task["assignees"] for task in result["tasks"]}

            assert assignees[nobody] == []
            assert assignees[board.working] == [
                {"kind": "agent", "id": board.dev, "name": "Dev", "status": "working"}
            ]
            assert assignees[board.stopped] == [
                {"kind": "agent", "id": board.dev, "name": "Dev", "status": "stopped"},
                {"kind": "agent", "id": board.reviewer, "name": "Reviewer", "status": "working"},
            ]
            assert [(a["kind"], a["id"], a["status"]) for a in assignees[board.unassigned]] == [
                ("person", board.person, "none")
            ]

    def test_assignees_take_the_same_queries_for_5_and_30_tasks(self) -> None:
        board = filter_board()
        caller = FakeAgent(workspace_id=board.workspace_id)
        arguments = {"board_id": board.board_id, "compact": True, "limit": 50}
        with CaptureQueriesContext(connection) as few:
            list_tasks.TOOL.handler(caller, arguments)
        more_stalled(board, 25)

        with CaptureQueriesContext(connection) as many:
            result = list_tasks.TOOL.handler(caller, arguments)

        assert len(result["tasks"]) == 30
        assert all(task["assignees"] for task in result["tasks"])
        assert len(many) == len(few)

    def test_q_and_assignee_person_id_narrow_the_board(self) -> None:
        board = filter_board()
        described = create_task.execute(
            board.workspace_id,
            board.column_ids[0],
            TaskData(title="Retry", description="When the webhook fails"),
            actor=a_person(),
        ).id
        caller = FakeAgent(workspace_id=board.workspace_id)

        def ids(**arguments: object) -> list[int]:
            result = list_tasks.TOOL.handler(caller, {"board_id": board.board_id, **arguments})
            return [task["id"] for task in result["tasks"]]

        assert ids(q="WEBHOOK") == [described]
        # compact leaves the description out, so it is not searched either.
        assert ids(q="WEBHOOK", compact=True) == []
        assert ids(q="ing", compact=True, limit=1, assignee_agent_id=board.dev) == [board.working]
        assert ids(assignee_person_id=board.person) == [board.unassigned]

    def test_a_person_of_another_workspace_is_a_tool_error(self) -> None:
        board = filter_board()
        stranger = a_person().id

        with pytest.raises(ToolError, match=rf"^Person {stranger} is not in this workspace\.$"):
            list_tasks.TOOL.handler(
                FakeAgent(workspace_id=board.workspace_id),
                {"board_id": board.board_id, "assignee_person_id": stranger},
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestBlockedBy:
    """K212.3: a blocked task names the keys it waits on, compact or not."""

    def test_a_blocked_task_names_its_open_dependencies(self) -> None:
        family = a_family()
        building = TaskFactory.create(key="K230", column=family.doing)
        set_task_dependencies.execute(
            family.workspace_id, family.parent.pk, [building.pk], actor=a_person()
        )
        caller = FakeAgent(workspace_id=family.workspace_id)

        for arguments in ({}, {"compact": True}, {"compact": True, "limit": 10}):
            result = list_tasks.TOOL.handler(caller, {"board_id": family.board_id, **arguments})
            blocked = {task["id"]: task.get("blocked_by") for task in result["tasks"]}

            assert blocked == {family.parent.pk: ["K230"], building.pk: None}


@pytest.mark.integration
@pytest.mark.django_db
class TestFieldFilter:
    """K276: `fields` keeps the tasks whose card field values pass it."""

    def test_fields_narrow_the_board_paged_or_not(self) -> None:
        board = field_board()
        caller = FakeAgent(workspace_id=board.workspace_id)

        def ids(fields: JSONObject, **arguments: object) -> list[int]:
            result = list_tasks.TOOL.handler(
                caller, {"board_id": board.board_id, "fields": fields, **arguments}
            )
            return [task["id"] for task in result["tasks"]]

        assert ids({"risk": {"in": ["high"]}, "due": {"max": "2026-11-30"}}) == [board.high]
        assert ids({"estimate": {"min": 9, "max": 9.0}}, compact=True, limit=10) == [board.low]
        assert ids({"pr": {"has": "X.IO"}}) == [board.high]
        assert ids({"risk": {"is": "empty"}}, limit=1) == [board.blank]

    @pytest.mark.parametrize(
        ("fields", "message"),
        [
            ({"old": {"is": "set"}}, "The field “old” is archived."),
            (
                {"size": {"is": "set"}},
                "This board has no field “size”. get_board lists its fields.",
            ),
            ({"risk": {"in": ["Huge"]}}, "“Risk” takes one of: Low, High."),
            ({"due": {"min": "tomorrow"}}, "“Due” takes a date as YYYY-MM-DD."),
            ({"estimate": {"has": "3"}}, "“Estimate” takes has only as a text or link field."),
        ],
    )
    def test_a_bad_field_filter_is_a_tool_error(self, fields: JSONObject, message: str) -> None:
        board = field_board()
        with pytest.raises(ToolError) as raised:
            list_tasks.TOOL.handler(
                FakeAgent(workspace_id=board.workspace_id),
                {"board_id": board.board_id, "fields": fields, "limit": 5},
            )
        assert str(raised.value) == message

    def test_fields_must_be_an_object(self) -> None:
        with pytest.raises(InvalidArguments, match="'fields' must be an object"):
            validate_arguments(list_tasks.TOOL.input_schema, {"board_id": 1, "fields": []})

    def test_a_field_filter_takes_the_same_queries_for_4_and_24_tasks(self) -> None:
        board = field_board()
        caller = FakeAgent(workspace_id=board.workspace_id)
        counts = []
        person = a_person()
        for arguments in (
            {"board_id": board.board_id, "fields": {"risk": {"is": "set"}}},
            {"board_id": board.board_id, "fields": {"risk": {"is": "set"}}, "limit": 50},
        ):
            with CaptureQueriesContext(connection) as few:
                list_tasks.TOOL.handler(caller, arguments)
            # The new tasks have values, so reading them one by one would show.
            for n in range(20):
                task = create_task.execute(
                    board.workspace_id, board.column_ids[0], TaskData(title=f"M{n}"), actor=person
                )
                update_task.execute(
                    board.workspace_id, task.id, TaskEdit(fields={"risk": "Low"}), actor=person
                )
            with CaptureQueriesContext(connection) as many:
                result = list_tasks.TOOL.handler(caller, arguments)
            counts.append((len(few), len(many)))
            assert len(result["tasks"]) == 2 + 20 * len(counts)

        assert all(few == many for few, many in counts)
