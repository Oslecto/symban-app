"""K257.2: card field values through the MCP tools: update_task and
create_task write them, get_task, list_tasks and get_board read them."""

import re
from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.boards.domain.card_fields import FieldInput
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns, set_board_fields
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import create_task, get_board, get_task, list_tasks, update_task
from apps.mcp.tools.base import JSONObject, ToolError, WriteTool
from apps.tasks._activity_helpers import activity_count
from apps.workspaces.factories import WorkspaceFactory, a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent
    from apps.boards.models import Board


@pytest.fixture
def board() -> "Board":
    board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
    set_board_fields.execute(
        board.workspace_id,
        board.id,
        [
            FieldInput(name="Deadline", type="date"),
            FieldInput(name="Estimate", type="number"),
            FieldInput(name="Risk", type="select", options=("Low", "High")),
        ],
        actor=a_person(),
    )
    return board


@pytest.fixture
def dev(board: "Board") -> "Agent":
    return AgentFactory.create(board=board, name="Dev")


def _create(dev: "Agent", board: "Board", **extra: object) -> JSONObject:
    column = list_columns.execute(board.workspace_id, board.id)[0]
    arguments = {"column_id": column.id, "title": "Call Acme", "event_id": "e1", **extra}
    result: JSONObject = create_task.TOOL.handler(dev, arguments)
    return result


def _fields(dev: "Agent", task_id: int) -> JSONObject:
    result: JSONObject = get_task.TOOL.handler(dev, {"task_id": task_id})
    fields: JSONObject = result["task"]["fields"]
    return fields


@pytest.mark.integration
@pytest.mark.django_db
class TestWrite:
    def test_an_agent_sets_changes_and_clears_values_and_get_task_shows_them(
        self, board: "Board", dev: "Agent"
    ) -> None:
        task_id = _create(dev, board)["task"]["id"]
        assert _fields(dev, task_id) == {}

        first = update_task.TOOL.handler(
            dev, {"task_id": task_id, "fields": {"estimate": "3", "deadline": "2026-11-28"}}
        )
        assert first["task"]["fields"] == {"deadline": "2026-11-28", "estimate": 3}
        update_task.TOOL.handler(
            dev, {"task_id": task_id, "fields": {"estimate": None, "risk": "high"}}
        )

        assert _fields(dev, task_id) == {"deadline": "2026-11-28", "risk": "High"}

    def test_idempotent_update_task_same_fields_write_no_entry(
        self, board: "Board", dev: "Agent"
    ) -> None:
        task_id = _create(dev, board)["task"]["id"]
        arguments = {"task_id": task_id, "fields": {"deadline": "2026-11-28"}}
        update_task.TOOL.handler(dev, arguments)
        before = activity_count()

        again = update_task.TOOL.handler(dev, arguments)

        assert activity_count() == before
        assert again["task"]["fields"] == {"deadline": "2026-11-28"}

    def test_create_task_with_fields_answers_them(self, board: "Board", dev: "Agent") -> None:
        result = _create(dev, board, fields={"risk": "Low", "estimate": 1.5})

        assert result["task"]["fields"] == {"estimate": 1.5, "risk": "Low"}
        assert _fields(dev, result["task"]["id"]) == {"estimate": 1.5, "risk": "Low"}

    def test_replay_create_task_with_fields_answers_the_first_task(
        self, board: "Board", dev: "Agent"
    ) -> None:
        first = _create(dev, board, fields={"deadline": "2026-11-28"})
        before = activity_count()

        second = _create(dev, board, fields={"deadline": "2026-11-28"})

        assert second == first
        assert activity_count() == before

    @pytest.mark.parametrize(
        ("fields", "message"),
        [
            ({"deadline": "next week"}, "“Deadline” takes a date as YYYY-MM-DD."),
            ({"owner": "Ana"}, "This board has no field “owner”. get_board lists its fields."),
            ({"estimate": True}, "“Estimate” takes a number."),
        ],
    )
    def test_an_invalid_value_is_a_tool_error_that_writes_nothing(
        self, board: "Board", dev: "Agent", fields: JSONObject, message: str
    ) -> None:
        task_id = _create(dev, board)["task"]["id"]
        before = activity_count()

        with pytest.raises(ToolError, match=f"^{re.escape(message)}$"):
            update_task.TOOL.handler(dev, {"task_id": task_id, "fields": fields})

        assert activity_count() == before
        assert _fields(dev, task_id) == {}

    def test_an_invalid_value_creates_no_task(self, board: "Board", dev: "Agent") -> None:
        with pytest.raises(ToolError, match="takes one of"):
            _create(dev, board, fields={"risk": "Medium"})

        assert list_tasks.TOOL.handler(dev, {"board_id": board.id})["tasks"] == []

    def test_the_answer_without_fields_is_unchanged(self, board: "Board", dev: "Agent") -> None:
        task_id = _create(dev, board)["task"]["id"]

        result = update_task.TOOL.handler(dev, {"task_id": task_id, "title": "Renamed"})

        assert "fields" not in result["task"]
        assert "fields" not in _create(dev, board, event_id="e2")["task"]

    @pytest.mark.parametrize(
        ("tool", "required"),
        [
            (update_task.TOOL, {"task_id": 1, "as_agent": 1}),
            (create_task.TOOL, {"title": "X", "event_id": "e1", "as_agent": 1}),
        ],
    )
    def test_fields_must_be_an_object(self, tool: WriteTool, required: JSONObject) -> None:
        with pytest.raises(InvalidArguments, match="'fields' must be an object"):
            validate_arguments(tool.input_schema, {**required, "fields": ["deadline"]})


@pytest.mark.integration
@pytest.mark.django_db
class TestRead:
    def test_list_tasks_and_get_board_carry_only_filled_values(
        self, board: "Board", dev: "Agent"
    ) -> None:
        filled = _create(dev, board, fields={"deadline": "2026-11-28"})["task"]["id"]
        empty = _create(dev, board, event_id="e2")["task"]["id"]

        listed = list_tasks.TOOL.handler(dev, {"board_id": board.id})["tasks"]
        compact = list_tasks.TOOL.handler(dev, {"board_id": board.id, "compact": True})["tasks"]
        cards = [
            card
            for column in get_board.TOOL.handler(dev, {"board_id": board.id})["columns"]
            for card in column["tasks"]
        ]

        for tasks in (listed, compact, cards):
            by_id = {task["id"]: task for task in tasks}
            assert by_id[filled]["fields"] == {"deadline": "2026-11-28"}
            assert "fields" not in by_id[empty]
