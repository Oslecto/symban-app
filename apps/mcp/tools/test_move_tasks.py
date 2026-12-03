import pytest

from apps.agents.factories import AgentFactory
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import move_tasks
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks._activity_helpers import activity_count
from apps.tasks._batch_helpers import a_batch
from apps.tasks.usecases import archive_task, list_tasks, set_task_dependencies


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveTasks:
    def test_moves_by_column_name_and_answers_where_each_task_ended(self) -> None:
        batch = a_batch("A", "B", "C")
        agent = AgentFactory.create(board_id=batch.board_id)
        a, b = batch.ids("A", "B")

        result = move_tasks.TOOL.handler(
            agent,
            {"task_ids": [b, a], "column_name": "doing", "comment": "Go", "event_id": "e-1"},
        )

        assert [t["id"] for t in result["tasks"]] == [b, a]
        first = result["tasks"][0]
        assert first == {
            "id": b,
            "key": "D2",
            "title": "B",
            "column_id": batch.doing,
            "position": 0,
            "archived": False,
            "parent_id": None,
            "column": {"id": batch.doing, "name": "Doing"},
            "comment_id": first["comment_id"],
        }
        assert isinstance(first["comment_id"], int)
        moved = list_tasks.execute(batch.workspace_id, batch.board_id, batch.doing)
        assert [t.title for t in moved] == ["B", "A"]

    def test_moves_by_column_id_from_a_position(self) -> None:
        batch = a_batch("A", "B", "C")
        agent = AgentFactory.create(board_id=batch.board_id)

        result = move_tasks.TOOL.handler(
            agent,
            {"task_ids": batch.ids("C"), "column_id": batch.todo, "position": 0, "event_id": "e"},
        )

        assert result["tasks"][0]["position"] == 0
        assert "comment_id" not in result["tasks"][0]

    def test_replay_move_tasks(self) -> None:
        batch = a_batch("A", "B")
        agent = AgentFactory.create(board_id=batch.board_id)
        arguments = {
            "task_ids": batch.ids("A", "B"),
            "column_id": batch.done,
            "comment": "Done",
            "event_id": "e",
        }

        first = move_tasks.TOOL.handler(agent, arguments)
        entries = activity_count()
        second = move_tasks.TOOL.handler(agent, arguments)

        assert second == first
        assert activity_count() == entries

    def test_needs_exactly_one_column(self) -> None:
        batch = a_batch("A")
        agent = AgentFactory.create(board_id=batch.board_id)

        for column in ({}, {"column_id": batch.done, "column_name": "Done"}):
            with pytest.raises(
                ToolError, match=r"^Give exactly one of column_id or column_name\.$"
            ):
                move_tasks.TOOL.handler(
                    agent, {"task_ids": batch.ids("A"), "event_id": "e", **column}
                )

    def test_archived_tasks_are_a_tool_error_naming_them(self) -> None:
        batch = a_batch("A")
        agent = AgentFactory.create(board_id=batch.board_id)
        archive_task.execute(batch.workspace_id, batch.tasks["A"], actor=batch.agent)

        with pytest.raises(ToolError, match=rf"^Archived tasks: {batch.tasks['A']}\. Restore"):
            move_tasks.TOOL.handler(
                agent, {"task_ids": batch.ids("A"), "column_id": batch.done, "event_id": "e"}
            )

    def test_a_blocked_task_moves_none_of_the_batch(self) -> None:
        batch = a_batch("A", "B", "C")
        agent = AgentFactory.create(board_id=batch.board_id)
        a, b, c = batch.ids("A", "B", "C")
        set_task_dependencies.execute(batch.workspace_id, b, [c], actor=batch.agent)
        entries = activity_count()
        arguments = {"task_ids": [a, b], "column_id": batch.doing, "comment": "Go", "event_id": "e"}

        with pytest.raises(ToolError, match=r"^D2 is blocked by D3\. It can move right once D3 "):
            move_tasks.TOOL.handler(agent, arguments)

        todo = list_tasks.execute(batch.workspace_id, batch.board_id, batch.todo)
        assert [t.title for t in todo] == ["A", "B", "C"]
        assert activity_count() == entries

    def test_replay_after_a_blocked_refusal_moves_once_unblocked(self) -> None:
        batch = a_batch("A", "B")
        agent = AgentFactory.create(board_id=batch.board_id)
        a, b = batch.ids("A", "B")
        set_task_dependencies.execute(batch.workspace_id, a, [b], actor=batch.agent)
        arguments = {"task_ids": [a], "column_id": batch.doing, "event_id": "e"}
        with pytest.raises(ToolError):
            move_tasks.TOOL.handler(agent, arguments)
        set_task_dependencies.execute(batch.workspace_id, a, [], actor=batch.agent)

        first = move_tasks.TOOL.handler(agent, arguments)
        entries = activity_count()
        second = move_tasks.TOOL.handler(agent, arguments)

        assert first["tasks"][0]["column_id"] == batch.doing
        assert second == first
        assert activity_count() == entries

    def test_an_unknown_column_name_is_a_tool_error(self) -> None:
        batch = a_batch("A")
        agent = AgentFactory.create(board_id=batch.board_id)

        with pytest.raises(ToolError, match=r"^Column \"Nowhere\" not found"):
            move_tasks.TOOL.handler(
                agent, {"task_ids": batch.ids("A"), "column_name": "Nowhere", "event_id": "e"}
            )


@pytest.mark.unit
class TestSchema:
    def test_is_registered(self) -> None:
        assert TOOLS["move_tasks"] is move_tasks.TOOL

    def test_refuses_more_than_50_ids(self) -> None:
        arguments = {"task_ids": list(range(1, 52)), "column_id": 1, "event_id": "e", "as_agent": 1}

        with pytest.raises(InvalidArguments, match=r"^'task_ids' must have at most 50 item"):
            validate_arguments(move_tasks.TOOL.input_schema, arguments)

    def test_refuses_a_negative_position(self) -> None:
        arguments = {"task_ids": [1], "position": -1, "event_id": "e", "as_agent": 1}

        with pytest.raises(InvalidArguments, match=r"^'position' must be at least 0\.$"):
            validate_arguments(move_tasks.TOOL.input_schema, arguments)
