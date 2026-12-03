"""The MCP adapter of transition_task (K174). The transition itself (order,
all or nothing, triggers) is tested on the use case."""

from typing import Any

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.transition_task import TOOL
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import assign_task, get_task, list_activity, set_task_dependencies
from apps.workspaces.factories import a_person


class Card:
    """A task in its first column, a "Review" column after it, and two agents
    of the board: Dev (who calls, assigned) and Reviewer."""

    def __init__(self) -> None:
        self.task = TaskFactory.create(position=0)
        board = self.task.column.board
        self.workspace_id = board.workspace_id
        self.review = ColumnFactory.create(board=board, name="Review", position=1)
        self.dev = AgentFactory.create(workspace_id=self.workspace_id, name="Dev")
        self.reviewer = AgentFactory.create(workspace_id=self.workspace_id, name="Reviewer")
        assign_task.execute(
            self.workspace_id, self.task.id, Actor.agent(self.dev.id), actor=a_person()
        )
        self.caller = FakeAgent(id=self.dev.id, name="Dev", workspace_id=self.workspace_id)

    def call(self, **arguments: Any) -> dict[str, Any]:
        base = {"task_id": self.task.id, "column_name": "review", "comment": "PR opened"}
        result: dict[str, Any] = TOOL.handler(self.caller, {**base, "event_id": "t1", **arguments})
        return result

    def kinds(self) -> list[str]:
        entries = list_activity.execute(self.workspace_id, self.task.id)
        return [e.kind.value for e in entries]

    def column_id(self) -> int:
        return get_task.execute(self.workspace_id, self.task.id).column_id

    def assignees(self) -> list[Actor]:
        return [a.actor for a in get_task.execute(self.workspace_id, self.task.id).assignees]


@pytest.fixture
def card(db: None) -> Card:
    return Card()


@pytest.mark.integration
@pytest.mark.django_db
class TestTransitionTask:
    def test_passes_the_card_and_answers_where_it_ended(self, card: Card) -> None:
        result = card.call(
            assign_agent_id=card.reviewer.id, status="stopped", position=0, replace=False
        )

        assert result["task"]["id"] == card.task.id
        assert result["task"]["column"] == {"id": card.review.id, "name": "Review"}
        assert result["task"]["position"] == 0
        comment = result["comment"]
        assert (comment["kind"], comment["text"], comment["actor"]["id"]) == (
            "comment",
            "PR opened",
            card.dev.id,
        )
        assert (result["assigned_agent_id"], result["status"]) == (card.reviewer.id, "stopped")
        assert card.kinds()[-4:] == ["comment", "moved", "assigned", "status_changed"]

    def test_without_the_optional_steps_answers_nulls(self, card: Card) -> None:
        result = card.call(column_id=card.review.id, column_name=None)

        assert (result["assigned_agent_id"], result["status"]) == (None, None)
        assert card.column_id() == card.review.id

    def test_replay_transition_task(self, card: Card) -> None:
        first = card.call(assign_agent_id=card.reviewer.id, status="stopped")
        kinds = card.kinds()

        second = card.call(assign_agent_id=card.reviewer.id, status="stopped")

        assert second == first
        assert card.kinds() == kinds

    def test_assigning_replaces_the_other_agents_by_default(self, card: Card) -> None:
        card.call(assign_agent_id=card.reviewer.id, status="stopped")

        assert card.assignees() == [Actor.agent(card.reviewer.id)]
        assert card.kinds()[-4:] == ["comment", "moved", "assigned", "unassigned"]

    def test_replace_false_only_adds(self, card: Card) -> None:
        card.call(assign_agent_id=card.reviewer.id, replace=False)

        assert card.assignees() == [Actor.agent(card.dev.id), Actor.agent(card.reviewer.id)]

    def test_replay_replace_removes_once(self, card: Card) -> None:
        card.call(assign_agent_id=card.reviewer.id)
        kinds = card.kinds()

        card.call(assign_agent_id=card.reviewer.id)

        assert card.kinds() == kinds
        assert kinds.count("unassigned") == 1

    def test_a_domain_error_is_a_tool_error_and_changes_nothing(self, card: Card) -> None:
        kinds = card.kinds()

        with pytest.raises(
            ToolError, match=r"^Only people and agents of this workspace can be assigned\.$"
        ):
            card.call(assign_agent_id=999_999)

        assert card.kinds() == kinds
        assert card.column_id() == card.task.column_id

    def test_a_blocked_task_moving_right_is_a_tool_error_and_changes_nothing(
        self, card: Card
    ) -> None:
        # The factory's column positions are a sequence: a column far to the
        # right makes the move surely a move right.
        ColumnFactory.create(board=card.task.column.board, name="Shipped", position=999)
        dependency = TaskFactory.create(key="K230", column=card.task.column, position=1)
        set_task_dependencies.execute(
            card.workspace_id, card.task.id, [dependency.id], actor=a_person()
        )
        kinds = card.kinds()

        with pytest.raises(
            ToolError,
            match=rf"^{card.task.key} is blocked by K230\. It can move right once K230 reaches "
            r"Shipped, or after the dependency is removed \(set_task_dependencies\)\.$",
        ):
            card.call(column_name="shipped", assign_agent_id=card.reviewer.id, status="stopped")

        assert card.kinds() == kinds
        assert card.column_id() == card.task.column_id

    def test_a_blank_comment_is_a_tool_error(self, card: Card) -> None:
        with pytest.raises(ToolError, match=r"^A comment needs some text\.$"):
            card.call(comment="   ")

        assert card.column_id() == card.task.column_id

    def test_both_column_id_and_column_name_is_a_tool_error(self, card: Card) -> None:
        with pytest.raises(ToolError, match=r"^Give exactly one of column_id or column_name\.$"):
            card.call(column_id=card.review.id)

    def test_no_column_is_a_tool_error(self, card: Card) -> None:
        with pytest.raises(ToolError, match=r"^Give exactly one of column_id or column_name\.$"):
            card.call(column_name=None)


@pytest.mark.unit
class TestTransitionTaskSchema:
    @pytest.mark.parametrize("missing", ["task_id", "comment", "event_id", "as_agent"])
    def test_requires_its_arguments(self, missing: str) -> None:
        arguments = {"task_id": 1, "column_id": 2, "comment": "Hi", "event_id": "t1", "as_agent": 3}
        del arguments[missing]

        with pytest.raises(InvalidArguments, match=f"^'{missing}' is required"):
            validate_arguments(TOOL.input_schema, arguments)

    def test_rejects_an_unknown_status(self) -> None:
        arguments = {
            "task_id": 1,
            "column_id": 2,
            "comment": "Hi",
            "event_id": "t1",
            "as_agent": 3,
            "status": "waiting",
        }

        with pytest.raises(InvalidArguments):
            validate_arguments(TOOL.input_schema, arguments)

    def test_replace_is_a_boolean(self) -> None:
        arguments = {"task_id": 1, "column_id": 2, "comment": "Hi", "event_id": "t1"}

        with pytest.raises(InvalidArguments):
            validate_arguments(TOOL.input_schema, {**arguments, "as_agent": 3, "replace": "yes"})
        validate_arguments(TOOL.input_schema, {**arguments, "as_agent": 3, "replace": False})
