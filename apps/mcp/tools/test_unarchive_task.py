import pytest

from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import new_board
from apps.mcp.tools import archive_tasks, unarchive_task
from apps.mcp.tools.base import ToolError
from apps.tasks._activity_helpers import timeline
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestUnarchiveTask:
    def test_restores_to_the_bottom_of_its_column_and_replays_safely(self) -> None:
        workspace_id, _, (todo, _, _) = new_board()
        a, _ = (
            create_task.execute(workspace_id, todo, TaskData(title=t), actor=a_person())
            for t in ("A", "B")
        )
        agent = AgentFactory.create(workspace_id=workspace_id)
        archive_tasks.TOOL.handler(agent, {"task_ids": [a.id], "event_id": "archive-a"})

        first = unarchive_task.TOOL.handler(agent, {"task_id": a.id})
        second = unarchive_task.TOOL.handler(agent, {"task_id": a.id})

        assert first == second
        assert (first["task"]["position"], first["task"]["archived"]) == (1, False)
        assert [kind for kind, *_ in timeline(a.id)] == ["created", "archived", "unarchived"]

    def test_a_task_of_another_workspace_is_a_tool_error(self) -> None:
        workspace_id, _, (todo, _, _) = new_board()
        task = create_task.execute(workspace_id, todo, TaskData(title="A"), actor=a_person())

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            unarchive_task.TOOL.handler(
                AgentFactory.create(workspace=WorkspaceFactory.create()), {"task_id": task.id}
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestCascade:
    def test_restoring_a_parent_returns_the_subtasks_it_brought_back(self) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)
        before = family.subtask("K54.2", family.todo, archived=True)
        agent = AgentFactory.create(workspace_id=family.workspace_id)
        archive_tasks.TOOL.handler(agent, {"task_ids": [family.parent.pk], "event_id": "archive-p"})

        first = unarchive_task.TOOL.handler(agent, {"task_id": family.parent.pk})
        replayed = unarchive_task.TOOL.handler(agent, {"task_id": family.parent.pk})

        assert first["cascaded_task_ids"] == [doing.pk]
        assert replayed["cascaded_task_ids"] == []
        assert [kind for kind, *_ in timeline(doing.pk)] == ["archived", "unarchived"]
        assert timeline(before.pk) == []
