from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import update_task
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import get_task, list_tasks
from apps.workspaces.factories import WorkspaceFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task


def _caller(task: "Task") -> FakeAgent:
    # A real agent: the "edited" timeline entry points at it.
    workspace_id = task.column.board.workspace_id
    return FakeAgent(
        id=AgentFactory.create(workspace_id=workspace_id).id, workspace_id=workspace_id
    )


def _stored(task: "Task") -> tuple[str, str]:
    """Re-read from the database, through the same use case agents read with."""
    stored = get_task.execute(task.column.board.workspace_id, task.pk)
    return stored.title, stored.description


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateTask:
    def test_saves_the_title_and_description(self) -> None:
        task = TaskFactory.create(title="Old", description="", position=0)

        result = update_task.TOOL.handler(
            _caller(task),
            {"task_id": task.pk, "title": " Call  Acme ", "description": "Before noon\n"},
        )

        assert result == {
            "task": {
                "id": task.pk,
                "key": task.key,
                "title": "Call Acme",
                "description": "Before noon",
                "column_id": task.column_id,
                "position": 0,
                "archived": False,
                "parent_id": None,
            }
        }
        assert _stored(task) == ("Call Acme", "Before noon")

    def test_only_the_description_keeps_the_title(self) -> None:
        task = TaskFactory.create(title="Spec", description="Old")

        update_task.TOOL.handler(_caller(task), {"task_id": task.pk, "description": ""})

        assert _stored(task) == ("Spec", "")

    def test_replay_ends_in_the_same_state(self) -> None:
        task = TaskFactory.create(title="Old", description="")
        arguments = {"task_id": task.pk, "title": "New", "description": "Notes"}

        first = update_task.TOOL.handler(_caller(task), arguments)
        second = update_task.TOOL.handler(_caller(task), arguments)

        assert first == second
        assert _stored(task) == ("New", "Notes")
        workspace_id, board_id = task.column.board.workspace_id, task.column.board_id
        assert [t.pk for t in list_tasks.execute(workspace_id, board_id)] == [task.pk]

    def test_needs_a_title_a_description_or_fields(self) -> None:
        task = TaskFactory.create(title="Spec")

        with pytest.raises(ToolError, match=r"^Give a title, a description or fields\.$"):
            update_task.TOOL.handler(_caller(task), {"task_id": task.pk})

    def test_a_blank_title_is_a_tool_error(self) -> None:
        task = TaskFactory.create(title="Spec")

        with pytest.raises(ToolError, match=r"^Task title is required\.$"):
            update_task.TOOL.handler(_caller(task), {"task_id": task.pk, "title": " "})

        assert _stored(task)[0] == "Spec"

    def test_an_invalid_mention_is_a_tool_error(self) -> None:
        # K115: not transient (a ToolError), so the agent fixes the mention.
        task = TaskFactory.create(description="Before")
        stranger = AgentFactory.create(board=BoardFactory.create())

        with pytest.raises(ToolError, match=rf"^Cannot mention agent:{stranger.pk}: "):
            update_task.TOOL.handler(
                _caller(task),
                {"task_id": task.pk, "description": f"@[Stranger](agent:{stranger.pk})"},
            )

        assert _stored(task)[1] == "Before"

    def test_hides_a_task_of_another_workspace_like_a_missing_one(self) -> None:
        task = TaskFactory.create(title="Spec")
        stranger = FakeAgent(workspace_id=WorkspaceFactory.create().id)

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            update_task.TOOL.handler(stranger, {"task_id": task.pk, "title": "Mine"})

        assert _stored(task)[0] == "Spec"

    def test_is_registered(self) -> None:
        assert TOOLS["update_task"] is update_task.TOOL


@pytest.mark.unit
class TestUpdateTaskSchema:
    def test_requires_a_task_id(self) -> None:
        with pytest.raises(InvalidArguments, match="'task_id' is required"):
            validate_arguments(update_task.TOOL.input_schema, {"title": "X"})

    def test_a_title_must_be_a_string(self) -> None:
        with pytest.raises(InvalidArguments, match="title"):
            validate_arguments(
                update_task.TOOL.input_schema, {"task_id": 1, "title": 5, "as_agent": 1}
            )
