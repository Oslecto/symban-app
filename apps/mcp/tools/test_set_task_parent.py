from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.mcp.tools.set_task_parent import TOOL
from apps.tasks._activity_helpers import timeline
from apps.tasks._subtask_helpers import Family, a_family
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import get_task, set_task_parent
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.mcp.tools.base import JSONObject
    from apps.tasks.models import Task


@pytest.fixture
def family(db: None) -> Family:
    return a_family()


@pytest.fixture
def child(family: Family) -> "Task":
    return TaskFactory.create(title="K54.1", column=family.doing)


def _caller(family: Family) -> FakeAgent:
    agent = AgentFactory.create(workspace_id=family.workspace_id, name="Dev")
    return FakeAgent(id=agent.id, name="Dev", workspace_id=family.workspace_id)


def _link(child: "Task", parent_id: int | None, event_id: str = "link-1") -> "JSONObject":
    return {"task_id": child.pk, "parent_id": parent_id, "event_id": event_id}


def _parent_id(task: "Task") -> int | None:
    parent = get_task.execute(task.column.board.workspace_id, task.pk).parent
    return None if parent is None else parent.id


@pytest.mark.integration
@pytest.mark.django_db
class TestSetTaskParent:
    def test_is_registered(self) -> None:
        assert TOOLS["set_task_parent"] is TOOL

    def test_links_the_task_as_the_calling_agent(self, family: Family, child: "Task") -> None:
        dev = _caller(family)

        result = TOOL.handler(dev, _link(child, family.parent.pk))

        assert result["task"]["parent_id"] == family.parent.pk
        assert _parent_id(child) == family.parent.pk
        [(kind, actor, _, payload)] = timeline(child.pk)
        assert (kind, actor, payload["parent"]) == (
            "edited",
            Actor.agent(dev.id),
            {"id": family.parent.pk, "name": "K54"},
        )

    def test_null_takes_the_task_out_of_its_parent(self, family: Family, child: "Task") -> None:
        dev = _caller(family)
        TOOL.handler(dev, _link(child, family.parent.pk))

        result = TOOL.handler(dev, _link(child, None, "unlink-1"))

        assert result["task"]["parent_id"] is None
        assert _parent_id(child) is None

    def test_replay_returns_the_task_and_does_not_link_it_again(
        self, family: Family, child: "Task"
    ) -> None:
        dev = _caller(family)
        TOOL.handler(dev, _link(child, family.parent.pk))
        set_task_parent.execute(family.workspace_id, child.pk, None, actor=a_person())

        replayed = TOOL.handler(dev, _link(child, family.parent.pk))

        assert replayed["task"]["parent_id"] is None
        assert _parent_id(child) is None
        assert len(timeline(child.pk)) == 2

    def test_idempotent_the_same_final_state_under_a_new_event_writes_nothing(
        self, family: Family, child: "Task"
    ) -> None:
        dev = _caller(family)
        TOOL.handler(dev, _link(child, family.parent.pk))

        TOOL.handler(dev, _link(child, family.parent.pk, "link-2"))

        assert _parent_id(child) == family.parent.pk
        assert len(timeline(child.pk)) == 1

    def test_a_broken_rule_is_a_tool_error(self, family: Family, child: "Task") -> None:
        dev = _caller(family)
        TOOL.handler(dev, _link(child, family.parent.pk))
        other = TaskFactory.create(column=family.todo)

        with pytest.raises(ToolError, match="subtask itself"):
            TOOL.handler(dev, {**_link(other, child.pk), "event_id": "deep-1"})

    def test_a_task_of_another_workspace_is_not_found(self, family: Family) -> None:
        foreign = TaskFactory.create()
        dev = _caller(family)

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            TOOL.handler(dev, _link(foreign, family.parent.pk))
        with pytest.raises(ToolError, match=r"^Parent task not found\.$"):
            TOOL.handler(dev, _link(family.parent, foreign.pk))

        assert _parent_id(foreign) is None


@pytest.mark.unit
class TestSchema:
    @pytest.mark.parametrize("missing", ["task_id", "parent_id", "event_id"])
    def test_requires(self, missing: str) -> None:
        arguments = {"task_id": 1, "parent_id": None, "event_id": "e"}
        del arguments[missing]

        with pytest.raises(InvalidArguments, match=f"'{missing}' is required"):
            validate_arguments(TOOL.input_schema, {**arguments, "as_agent": 1})

    def test_parent_id_is_an_id_or_null(self) -> None:
        with pytest.raises(InvalidArguments, match="'parent_id' must be an integer or null"):
            validate_arguments(
                TOOL.input_schema, {"task_id": 1, "parent_id": "2", "event_id": "e", "as_agent": 1}
            )
