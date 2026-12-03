from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.mcp.tools.set_task_dependencies import TOOL
from apps.tasks._activity_helpers import timeline
from apps.tasks._subtask_helpers import Family, a_family
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import get_task, set_task_dependencies
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.mcp.tools.base import JSONObject
    from apps.tasks.models import Task


@pytest.fixture
def family(db: None) -> Family:
    return a_family()


@pytest.fixture
def task(family: Family) -> "Task":
    return TaskFactory.create(title="Ship", key="K231", column=family.todo)


@pytest.fixture
def building(family: Family) -> "Task":
    return TaskFactory.create(title="Build", key="K230", column=family.doing)


def _caller(family: Family) -> FakeAgent:
    agent = AgentFactory.create(workspace_id=family.workspace_id, name="Dev")
    return FakeAgent(id=agent.id, name="Dev", workspace_id=family.workspace_id)


def _set(task: "Task", ids: list[int], event_id: str = "deps-1") -> "JSONObject":
    return {"task_id": task.pk, "depends_on": ids, "event_id": event_id}


def _depends_on(family: Family, task: "Task") -> list[str]:
    return [d.key for d in get_task.execute(family.workspace_id, task.pk).depends_on]


@pytest.mark.integration
@pytest.mark.django_db
class TestSetTaskDependencies:
    def test_is_registered(self) -> None:
        assert TOOLS["set_task_dependencies"] is TOOL

    def test_sets_the_list_as_the_calling_agent(
        self, family: Family, task: "Task", building: "Task"
    ) -> None:
        dev = _caller(family)

        result = TOOL.handler(dev, _set(task, [building.pk]))

        assert result == {
            "task_id": task.pk,
            "depends_on": [
                {
                    "id": building.pk,
                    "key": "K230",
                    "title": "Build",
                    "column": {"id": family.doing.pk, "name": "Doing"},
                    "done": False,
                }
            ],
            "blocked": True,
        }
        [(kind, actor, _, payload)] = timeline(task.pk)
        assert (kind, actor, payload["dependency"]["key"], payload["added"]) == (
            "edited",
            Actor.agent(dev.id),
            "K230",
            True,
        )

    def test_an_empty_list_clears(self, family: Family, task: "Task", building: "Task") -> None:
        dev = _caller(family)
        TOOL.handler(dev, _set(task, [building.pk]))

        result = TOOL.handler(dev, _set(task, [], "clear-1"))

        assert (result["depends_on"], result["blocked"]) == ([], False)
        assert _depends_on(family, task) == []

    def test_replay_answers_with_the_list_and_sets_nothing_again(
        self, family: Family, task: "Task", building: "Task"
    ) -> None:
        dev = _caller(family)
        TOOL.handler(dev, _set(task, [building.pk]))
        set_task_dependencies.execute(family.workspace_id, task.pk, [], actor=a_person())

        replayed = TOOL.handler(dev, _set(task, [building.pk]))

        assert replayed["depends_on"] == []
        assert _depends_on(family, task) == []
        assert len(timeline(task.pk)) == 2

    def test_idempotent_the_same_list_under_a_new_event_writes_nothing(
        self, family: Family, task: "Task", building: "Task"
    ) -> None:
        dev = _caller(family)
        TOOL.handler(dev, _set(task, [building.pk]))

        TOOL.handler(dev, _set(task, [building.pk], "deps-2"))

        assert _depends_on(family, task) == ["K230"]
        assert len(timeline(task.pk)) == 1

    @pytest.mark.parametrize(
        ("target", "message"),
        [
            ("itself", r"^A task cannot depend on itself\.$"),
            ("parent", "cannot depend on its own parent"),
            ("other board", r"^A dependency must be a task of the same board\.$"),
            ("cycle", r"^K230 already depends on K231, directly or through other tasks"),
        ],
    )
    def test_a_broken_rule_is_a_tool_error(
        self, family: Family, task: "Task", building: "Task", target: str, message: str
    ) -> None:
        dev = _caller(family)
        dependent = task
        if target == "itself":
            ids = [task.pk]
        elif target == "parent":
            dependent = family.subtask("K54.1", family.todo)
            ids = [family.parent.pk]
        elif target == "other board":
            ids = [TaskFactory.create(column__board__workspace_id=family.workspace_id).pk]
        else:
            set_task_dependencies.execute(
                family.workspace_id, building.pk, [task.pk], actor=a_person()
            )
            ids = [building.pk]

        with pytest.raises(ToolError, match=message):
            TOOL.handler(dev, _set(dependent, ids))

        assert _depends_on(family, dependent) == []

    def test_a_task_of_another_workspace_is_not_found(self, family: Family, task: "Task") -> None:
        foreign = TaskFactory.create()
        dev = _caller(family)

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            TOOL.handler(dev, _set(foreign, [task.pk]))
        with pytest.raises(ToolError, match=r"^Dependency task not found\.$"):
            TOOL.handler(dev, _set(task, [foreign.pk]))


@pytest.mark.unit
class TestSchema:
    @pytest.mark.parametrize("missing", ["task_id", "depends_on", "event_id"])
    def test_requires(self, missing: str) -> None:
        arguments: JSONObject = {"task_id": 1, "depends_on": [], "event_id": "e"}
        del arguments[missing]

        with pytest.raises(InvalidArguments, match=f"'{missing}' is required"):
            validate_arguments(TOOL.input_schema, {**arguments, "as_agent": 1})

    def test_at_most_ten_dependencies(self) -> None:
        arguments = {"task_id": 1, "depends_on": list(range(1, 12)), "event_id": "e"}

        with pytest.raises(InvalidArguments, match="depends_on"):
            validate_arguments(TOOL.input_schema, {**arguments, "as_agent": 1})
