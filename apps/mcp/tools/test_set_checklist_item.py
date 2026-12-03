from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.set_checklist_item import TOOL
from apps.tasks._activity_helpers import timeline
from apps.tasks.domain.checklists import ChecklistItemChange
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import get_task, set_checklist_item
from apps.workspaces.factories import WorkspaceFactory, a_person

if TYPE_CHECKING:
    from apps.mcp.tools.base import JSONObject
    from apps.tasks.models import Task

DESCRIPTION = "- [x] Domain\n- [ ] Use case"


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create(title="Ship K34", description=DESCRIPTION)


def _caller(task: "Task") -> FakeAgent:
    workspace_id = task.column.board.workspace_id
    agent = AgentFactory.create(workspace_id=workspace_id, name="Coder")
    return FakeAgent(id=agent.id, name="Coder", workspace_id=workspace_id)


def _check(task: "Task", **overrides: object) -> "JSONObject":
    return {
        "task_id": task.id,
        "item": 1,
        "item_text": "Use case",
        "checked": True,
        "event_id": "check-1",
        **overrides,
    }


def _description(task: "Task") -> str:
    return get_task.execute(task.column.board.workspace_id, task.pk).description


@pytest.mark.integration
@pytest.mark.django_db
class TestSetChecklistItem:
    def test_checks_the_item_as_the_calling_agent(self, task: "Task") -> None:
        coder = _caller(task)

        result = TOOL.handler(coder, _check(task))

        assert result["task"]["description"] == "- [x] Domain\n- [x] Use case"
        assert _description(task) == "- [x] Domain\n- [x] Use case"
        [(kind, actor, _, payload)] = timeline(task.pk)
        assert (kind, actor, payload["checklist_item"]) == (
            "edited",
            Actor.agent(coder.id),
            {"index": 1, "text": "Use case", "checked": True},
        )

    def test_replay_returns_the_task_and_does_not_set_the_item_again(self, task: "Task") -> None:
        coder = _caller(task)
        TOOL.handler(coder, _check(task))
        set_checklist_item.execute(  # meanwhile, a person unchecks it
            task.column.board.workspace_id,
            task.pk,
            ChecklistItemChange(1, "Use case", checked=False),
            actor=a_person(),
        )

        replayed = TOOL.handler(coder, _check(task))

        assert replayed["task"]["description"] == DESCRIPTION
        assert _description(task) == DESCRIPTION
        assert len(timeline(task.pk)) == 2

    def test_a_stale_item_is_a_tool_error_and_writes_nothing(self, task: "Task") -> None:
        with pytest.raises(ToolError, match=r"^The description changed: "):
            TOOL.handler(_caller(task), _check(task, item_text="Use case (old)"))

        assert (_description(task), timeline(task.pk)) == (DESCRIPTION, [])

    def test_a_blank_event_id_is_a_tool_error(self, task: "Task") -> None:
        with pytest.raises(ToolError, match=r"^event_id is required\.$"):
            TOOL.handler(_caller(task), _check(task, event_id="  "))

        assert _description(task) == DESCRIPTION

    def test_a_task_of_another_workspace_is_not_found(self, task: "Task") -> None:
        outsider = FakeAgent(id=AgentFactory.create().id, workspace_id=WorkspaceFactory.create().id)

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            TOOL.handler(outsider, _check(task))

    @pytest.mark.parametrize("missing", ["task_id", "item", "item_text", "checked", "event_id"])
    def test_requires_its_arguments(self, missing: str) -> None:
        arguments = {"task_id": 1, "item": 0, "item_text": "x", "checked": True, "event_id": "e"}
        del arguments[missing]

        with pytest.raises(InvalidArguments, match=f"^'{missing}' is required"):
            validate_arguments(TOOL.input_schema, arguments)

    def test_the_item_is_an_index_from_zero(self) -> None:
        arguments = {"task_id": 1, "item": -1, "item_text": "x", "checked": True, "event_id": "e"}
        arguments["as_agent"] = 1

        with pytest.raises(InvalidArguments, match=r"^'item' must be at least 0\.$"):
            validate_arguments(TOOL.input_schema, arguments)
