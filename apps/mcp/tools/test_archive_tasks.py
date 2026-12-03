import pytest

from apps.agents.factories import AgentFactory
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import archive_tasks
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks._batch_helpers import a_batch
from apps.tasks._subtask_helpers import a_family
from apps.tasks.factories import TaskFactory


def _arguments(task_ids: list[int], **more: object) -> dict[str, object]:
    return {"task_ids": task_ids, "event_id": "clear-done-1", **more}


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveTasks:
    def test_archives_and_answers_each_task_with_its_comment(self) -> None:
        batch = a_batch("A", "B")
        agent = AgentFactory.create(board_id=batch.board_id)
        a, b = batch.ids("A", "B")

        result = archive_tasks.TOOL.handler(agent, _arguments([b, a], comment="Archived."))

        comment_b, comment_a = (timeline(task_id)[-2] for task_id in (b, a))
        assert (comment_a[0], comment_a[2], comment_b[2]) == ("comment", "Archived.", "Archived.")
        ids = {t["id"]: t["comment_id"] for t in result["tasks"]}
        assert [t["id"] for t in result["tasks"]] == [b, a]
        assert ids[a] != ids[b]
        assert result["tasks"][0] == {
            "id": b,
            "key": "D2",
            "title": "B",
            "column_id": batch.todo,
            "position": None,
            "archived": True,
            "parent_id": None,
            "comment_id": ids[b],
        }
        assert result["cascaded_task_ids"] == []

    def test_without_a_comment_answers_no_comment_id(self) -> None:
        batch = a_batch("A")
        agent = AgentFactory.create(board_id=batch.board_id)

        result = archive_tasks.TOOL.handler(agent, _arguments(batch.ids("A")))

        assert "comment_id" not in result["tasks"][0]

    def test_answers_the_subtasks_taken_along(self) -> None:
        family = a_family()
        sub = family.subtask("K54.1", family.doing)
        agent = AgentFactory.create(board_id=family.board_id)

        result = archive_tasks.TOOL.handler(agent, _arguments([family.parent.pk]))

        assert result["cascaded_task_ids"] == [sub.pk]

    def test_replay_archive_tasks(self) -> None:
        batch = a_batch("A", "B")
        agent = AgentFactory.create(board_id=batch.board_id)

        first = archive_tasks.TOOL.handler(agent, _arguments(batch.ids("A", "B"), comment="Bye"))
        entries = activity_count()
        second = archive_tasks.TOOL.handler(agent, _arguments(batch.ids("A", "B"), comment="Bye"))

        assert second == first
        assert activity_count() == entries

    def test_a_task_of_another_workspace_is_a_tool_error_naming_it(self) -> None:
        batch = a_batch("A")
        agent = AgentFactory.create(board_id=batch.board_id)
        theirs = TaskFactory.create().pk

        with pytest.raises(ToolError, match=rf"^Tasks not found: {theirs}\.$"):
            archive_tasks.TOOL.handler(agent, _arguments([batch.tasks["A"], theirs]))

    def test_an_agent_of_another_board_is_a_tool_error(self) -> None:
        batch = a_batch("A")
        stranger = TaskFactory.create(column__board__workspace_id=batch.workspace_id)
        agent = AgentFactory.create(board_id=stranger.column.board_id)

        with pytest.raises(ToolError, match=r"^as_agent \d+ belongs to board"):
            archive_tasks.TOOL.handler(agent, _arguments(batch.ids("A")))

    def test_repeated_ids_are_a_tool_error(self) -> None:
        batch = a_batch("A")
        agent = AgentFactory.create(board_id=batch.board_id)

        with pytest.raises(ToolError, match=r"^Give 1 to 50 distinct task ids\.$"):
            archive_tasks.TOOL.handler(agent, _arguments(batch.ids("A") * 2))

    def test_a_blank_event_id_is_a_tool_error(self) -> None:
        batch = a_batch("A")
        agent = AgentFactory.create(board_id=batch.board_id)

        with pytest.raises(ToolError):
            archive_tasks.TOOL.handler(agent, {"task_ids": batch.ids("A"), "event_id": "  "})


@pytest.mark.unit
class TestSchema:
    def test_is_registered(self) -> None:
        assert TOOLS["archive_tasks"] is archive_tasks.TOOL

    @pytest.mark.parametrize("task_ids", [[], list(range(1, 52))])
    def test_refuses_an_empty_or_too_long_list(self, task_ids: list[int]) -> None:
        arguments = {"task_ids": task_ids, "event_id": "e", "as_agent": 1}

        with pytest.raises(InvalidArguments, match=r"^'task_ids' must have at"):
            validate_arguments(archive_tasks.TOOL.input_schema, arguments)

    def test_requires_the_event_id(self) -> None:
        with pytest.raises(InvalidArguments, match=r"^'event_id' is required\.$"):
            validate_arguments(archive_tasks.TOOL.input_schema, {"task_ids": [1], "as_agent": 1})
