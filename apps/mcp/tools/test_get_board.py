from datetime import timedelta

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.card_fields import FieldInput
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import (
    create_board,
    list_columns,
    set_board_fields,
    set_column_trigger,
    update_board,
)
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import get_board
from apps.mcp.tools.base import JSONObject, ToolError
from apps.tasks._stalled_helpers import quiet_for, status_changed_at
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import assign_task, set_agent_status, set_task_dependencies
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory, a_person
from core.canonical import public_url


@pytest.mark.integration
@pytest.mark.django_db
class TestGetBoard:
    def test_says_an_archived_board_is_archived(self) -> None:
        # K157.6: reads still work on an archived board, and say so.
        workspace = WorkspaceFactory.create()
        create_board.execute(workspace.id, BoardData(name="Sales"))
        old = create_board.execute(workspace.id, BoardData(name="Old"))
        update_board.execute(workspace.id, old.id, archived=True, actor=a_person())

        result = get_board.TOOL.handler(FakeAgent(workspace_id=workspace.id), {"board_id": old.id})

        assert result["board"] == {
            "id": old.id,
            "name": "Old",
            "key_prefix": "O",
            "archived": True,
            "url": public_url(f"/b/{old.id}-old/"),
        }

    def test_returns_the_boards_card_fields_in_order(self) -> None:
        # K257: what each card of the board can fill in.
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        set_board_fields.execute(
            workspace.id,
            board.id,
            [
                FieldInput(name="Risk", type="select", options=("Low", "High")),
                FieldInput(name="Deadline", type="date", on_card=True),
            ],
        )

        result = get_board.TOOL.handler(
            FakeAgent(workspace_id=workspace.id), {"board_id": board.id}
        )

        assert result["fields"] == [
            {"key": "risk", "name": "Risk", "type": "select", "options": ["Low", "High"]},
            {"key": "deadline", "name": "Deadline", "type": "date", "on_card": True},
        ]

    def test_returns_the_columns_left_to_right_with_their_cards(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo, doing, done = list_columns.execute(workspace.id, board.id)
        call = TaskFactory.create(column=todo, title="Call Acme", position=0)
        lead = TaskFactory.create(column=todo, title="Qualify lead", position=1)
        draft = TaskFactory.create(column=doing, title="Draft proposal", position=0)
        set_column_trigger.execute(workspace.id, doing.id, is_trigger=True)

        result = get_board.TOOL.handler(
            FakeAgent(workspace_id=workspace.id), {"board_id": board.id}
        )

        assert result == {
            "board": {
                "id": board.id,
                "name": "Sales",
                "key_prefix": "S",
                "archived": False,
                "url": public_url(f"/b/{board.id}-sales/"),
            },
            "fields": [],
            "columns": [
                {
                    "id": todo.pk,
                    "name": "To do",
                    "position": 0,
                    "is_trigger": False,
                    "tasks": [
                        {
                            "id": call.pk,
                            "key": call.key,
                            "title": "Call Acme",
                            "assignees": [],
                            "parent_id": None,
                            "progress": None,
                            "last_activity_at": None,
                            "stalled": False,
                            "attachment_count": 0,
                        },
                        {
                            "id": lead.pk,
                            "key": lead.key,
                            "title": "Qualify lead",
                            "assignees": [],
                            "parent_id": None,
                            "progress": None,
                            "last_activity_at": None,
                            "stalled": False,
                            "attachment_count": 0,
                        },
                    ],
                },
                {
                    "id": doing.pk,
                    "name": "Doing",
                    "position": 1,
                    "is_trigger": True,
                    "tasks": [
                        {
                            "id": draft.pk,
                            "key": draft.key,
                            "title": "Draft proposal",
                            "assignees": [],
                            "parent_id": None,
                            "progress": None,
                            "last_activity_at": None,
                            "stalled": False,
                            "attachment_count": 0,
                        }
                    ],
                },
                {"id": done.pk, "name": "Done", "position": 2, "is_trigger": False, "tasks": []},
            ],
        }

    def test_shows_each_assignee_and_each_agent_status(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        task = TaskFactory.create(column=todo, title="Call Acme", position=0)
        coder = AgentFactory.create(workspace=workspace, name="Coder")
        ana = UserFactory.create(first_name="Ana", last_name="Lima")
        MembershipFactory.create(user=ana, workspace=workspace)
        assign_task.execute(
            workspace.id, task.pk, Actor.agent(coder.pk), actor=Actor.agent(coder.pk)
        )
        assign_task.execute(workspace.id, task.pk, Actor.person(ana.pk), actor=Actor.person(ana.pk))
        set_agent_status.execute(Actor.agent(coder.pk), task.pk, AgentStatus.WORKING)

        result = get_board.TOOL.handler(
            FakeAgent(workspace_id=workspace.id), {"board_id": board.id}
        )

        since = status_changed_at(task.pk, coder.pk)
        assert since is not None
        assert result["columns"][0]["tasks"][0]["assignees"] == [
            {
                "kind": "agent",
                "id": coder.pk,
                "name": "Coder",
                "status": "working",
                "status_since": since.isoformat(),
                "archived": False,
                # Set outside an MCP call: no connection (K240).
                "via": None,
            },
            {
                "kind": "person",
                "id": ana.pk,
                "name": "Ana Lima",
                "status": "none",
                "status_since": None,
                "archived": False,
                "via": None,
            },
        ]

    def test_a_working_agent_on_a_quiet_task_is_stalled(self) -> None:
        # K70: what the orchestrator reads to find work that looks stuck.
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Dev"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        task = TaskFactory.create(column=todo, title="K62", position=0)
        agent = Actor.agent(AgentFactory.create(board=board).pk)
        assign_task.execute(workspace.id, task.pk, agent, actor=agent)
        set_agent_status.execute(agent, task.pk, AgentStatus.WORKING)
        quiet_since = quiet_for(task.pk, timedelta(minutes=34))

        result = get_board.TOOL.handler(
            FakeAgent(workspace_id=workspace.id), {"board_id": board.id}
        )

        card = result["columns"][0]["tasks"][0]
        assert (card["last_activity_at"], card["stalled"]) == (quiet_since.isoformat(), True)

    def test_hides_a_board_of_another_workspace_like_a_missing_one(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        agent = FakeAgent(workspace_id=WorkspaceFactory.create().id)

        with pytest.raises(ToolError, match=rf"^Board {theirs.id} not found in this workspace\.$"):
            get_board.TOOL.handler(agent, {"board_id": theirs.id})


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtasks:
    def test_each_task_names_its_parent_and_parents_carry_progress(self) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.doing)
        family.subtask("K54.2", family.done)

        result = get_board.TOOL.handler(
            FakeAgent(workspace_id=family.workspace_id), {"board_id": family.board_id}
        )

        tasks = {t["id"]: t for column in result["columns"] for t in column["tasks"]}
        assert tasks[family.parent.pk]["parent_id"] is None
        assert tasks[family.parent.pk]["progress"] == {"done": 1, "total": 2, "waiting": 0}
        assert (tasks[child.pk]["parent_id"], tasks[child.pk]["progress"]) == (
            family.parent.pk,
            None,
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestLighterReads:
    """K203.5: column_id, compact and limit/cursor, as in list_tasks."""

    def _board(self) -> tuple[FakeAgent, int, list[int], list[int]]:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Sales"))
        todo, doing, done = list_columns.execute(workspace.id, board.id)
        tasks = [
            TaskFactory.create(column=todo, position=0).pk,
            TaskFactory.create(column=todo, position=1).pk,
            TaskFactory.create(column=doing, position=0).pk,
        ]
        columns = [todo.pk, doing.pk, done.pk]
        return FakeAgent(workspace_id=workspace.id), board.id, columns, tasks

    def test_column_id_returns_only_that_column(self) -> None:
        scope, board_id, columns, (a, b, _c) = self._board()

        result = get_board.TOOL.handler(scope, {"board_id": board_id, "column_id": columns[0]})

        assert [(c["id"], [t["id"] for t in c["tasks"]]) for c in result["columns"]] == [
            (columns[0], [a, b])
        ]
        assert "next_cursor" not in result

    def test_compact_leaves_out_progress_and_attachments(self) -> None:
        scope, board_id, _columns, (a, _b, _c) = self._board()

        result = get_board.TOOL.handler(scope, {"board_id": board_id, "compact": True})

        task = result["columns"][0]["tasks"][0]
        assert task == {
            "id": a,
            "key": task["key"],
            "title": task["title"],
            "assignees": [],
            "parent_id": None,
            "last_activity_at": None,
            "stalled": False,
        }

    def test_a_blocked_card_names_its_open_dependencies_compact_or_not(self) -> None:
        family = a_family()
        building = TaskFactory.create(key="K230", column=family.doing)
        set_task_dependencies.execute(
            family.workspace_id, family.parent.pk, [building.pk], actor=a_person()
        )
        scope = FakeAgent(workspace_id=family.workspace_id)

        for compact in (False, True):
            result = get_board.TOOL.handler(
                scope, {"board_id": family.board_id, "compact": compact}
            )
            cards = {t["id"]: t for c in result["columns"] for t in c["tasks"]}

            assert cards[family.parent.pk]["blocked_by"] == ["K230"]
            assert "blocked_by" not in cards[building.pk]

    def test_limit_and_cursor_page_like_list_tasks(self) -> None:
        scope, board_id, _columns, (a, b, c) = self._board()

        first = get_board.TOOL.handler(scope, {"board_id": board_id, "limit": 2})
        second = get_board.TOOL.handler(
            scope, {"board_id": board_id, "limit": 2, "cursor": first["next_cursor"]}
        )

        def ids(result: JSONObject) -> list[list[int]]:
            return [[t["id"] for t in column["tasks"]] for column in result["columns"]]

        assert (ids(first), first["has_more"]) == ([[a, b], [], []], True)
        assert (ids(second), second["next_cursor"], second["has_more"]) == (
            [[], [c], []],
            None,
            False,
        )

    def test_q_finds_cards_like_the_boards_search_box(self) -> None:
        scope, board_id, _columns, _tasks = self._board()
        doing = list_columns.execute(scope.workspace_id, board_id)[1]
        found = TaskFactory.create(column=doing, key="S13", title="Revisar ação")

        by_key = get_board.TOOL.handler(scope, {"board_id": board_id, "q": "s13"})
        by_title = get_board.TOOL.handler(scope, {"board_id": board_id, "q": "AÇÃO"})

        for result in (by_key, by_title):
            assert [[t["id"] for t in c["tasks"]] for c in result["columns"]] == [
                [],
                [found.pk],
                [],
            ]

    def test_refuses_a_column_of_another_board(self) -> None:
        scope, board_id, _columns, _tasks = self._board()
        other = create_board.execute(scope.workspace_id, BoardData(name="Other"))
        theirs = list_columns.execute(scope.workspace_id, other.id)[0]

        with pytest.raises(ToolError, match=r"^Column not found\.$"):
            get_board.TOOL.handler(scope, {"board_id": board_id, "column_id": theirs.pk})

    def test_refuses_an_invalid_cursor(self) -> None:
        scope, board_id, _columns, _tasks = self._board()

        with pytest.raises(ToolError, match=r"^Invalid cursor\.$"):
            get_board.TOOL.handler(scope, {"board_id": board_id, "cursor": "nope"})

    def test_the_schema_takes_the_new_arguments_and_bounds_limit_like_list_tasks(self) -> None:
        schema = get_board.TOOL.input_schema
        arguments: JSONObject = {
            "board_id": 1,
            "column_id": 2,
            "compact": True,
            "limit": 200,
            "cursor": "c",
            "q": "al3",
        }

        assert validate_arguments(schema, arguments) == arguments
        with pytest.raises(InvalidArguments, match="limit"):
            validate_arguments(schema, {"board_id": 1, "limit": 201})
