from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.column_names import ColumnName
from apps.boards.domain.entities import BoardData
from apps.boards.factories import BoardFactory
from apps.boards.usecases import create_board, list_columns
from apps.mcp._mcp_helpers import FakeAgent, FakeDomainError, FakeTask
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import create_task
from apps.mcp.tools.base import JSONObject, ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks._subtask_helpers import a_family
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import create_tag, get_task, list_tasks
from apps.workspaces.factories import WorkspaceFactory, a_person
from core.canonical import public_url

if TYPE_CHECKING:
    from apps.agents.models import Agent
    from apps.boards.models import Board, Column


@dataclass
class FakeCreateTask:
    """Records each call. Deduplicates by (agent, event_id) the way the real
    use case must, through its processed-event table."""

    calls: list[tuple[int, int, int | ColumnName | None, str, str, str, int | None, int | None]] = (
        field(default_factory=list)
    )
    created: dict[tuple[int, str], FakeTask] = field(default_factory=dict)
    # K178: (assignee, tag_ids) of each call, apart so the calls above keep their shape.
    extras: list[tuple[Actor | None, tuple[int, ...]]] = field(default_factory=list)

    def __call__(
        self,
        agent_id: int,
        workspace_id: int,
        column: int | ColumnName | None,
        title: str,
        description: str,
        event_id: str,
        parent_id: int | None,
        board_id: int | None,
        *,
        assignee: Actor | None,
        tag_ids: tuple[int, ...],
        fields: JSONObject | None = None,
    ) -> FakeTask:
        self.extras.append((assignee, tag_ids))
        self.calls.append(
            (agent_id, workspace_id, column, title, description, event_id, parent_id, board_id)
        )
        if not title.strip():
            raise FakeDomainError("Task title is required.")
        key = (agent_id, event_id)
        if key not in self.created:
            position = len(self.created)
            column_id = column if isinstance(column, int) else 100
            number = len(self.created) + 1
            self.created[key] = FakeTask(number, title, column_id, position, key=f"K{number}")
        return self.created[key]


ARGUMENTS = {"column_id": 100, "title": "Write the spec", "event_id": "evt-1"}


def fake_url(workspace_id: int, task_id: int) -> str:
    """Stands in for the read of the new card's page URL (K345)."""
    return f"https://symban.test/{workspace_id}/t/{task_id}/"


def fake_card(workspace_id: int, task_id: int) -> JSONObject:
    """Stands in for the read of the new task's assignees and tags."""
    return {"assignees": [{"read": (workspace_id, task_id)}], "tags": []}


@pytest.mark.unit
class TestCreateTask:
    def test_creates_the_task_as_the_calling_agent_in_its_workspace(self) -> None:
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), card_url=fake_url)

        result = tool.handler(FakeAgent(id=12, workspace_id=3), ARGUMENTS)

        assert use_case.calls == [(12, 3, 100, "Write the spec", "", "evt-1", None, None)]
        assert result == {
            "task": {
                "id": 1,
                "key": "K1",
                "title": "Write the spec",
                "description": "",
                "column_id": 100,
                "position": 0,
                "archived": False,
                "parent_id": None,
                "url": "https://symban.test/3/t/1/",
            }
        }

    def test_passes_the_description(self) -> None:
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), card_url=fake_url)

        tool.handler(FakeAgent(), {**ARGUMENTS, "description": "Two pages"})

        assert use_case.calls[0][4] == "Two pages"

    def test_replay_with_the_same_event_id_returns_the_same_task(self) -> None:
        # The tool forwards agent and event_id unchanged on every call, which
        # is what lets the use case answer a retry with the original task.
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), card_url=fake_url)

        first = tool.handler(FakeAgent(id=12), ARGUMENTS)
        second = tool.handler(FakeAgent(id=12), ARGUMENTS)

        assert first == second
        assert use_case.calls[0] == use_case.calls[1]
        assert len(use_case.created) == 1

    def test_returns_a_domain_error_as_a_tool_error(self) -> None:
        tool = create_task.build(FakeCreateTask(), (FakeDomainError,))

        with pytest.raises(ToolError, match=r"^Task title is required\.$"):
            tool.handler(FakeAgent(), {**ARGUMENTS, "title": "   "})

    def test_passes_the_parent_with_or_without_a_column(self) -> None:
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), card_url=fake_url)
        subtask = {"title": "K54.1", "parent_id": 7}

        tool.handler(FakeAgent(id=12, workspace_id=3), {**subtask, "event_id": "a"})
        tool.handler(
            FakeAgent(id=12, workspace_id=3), {**subtask, "column_id": 100, "event_id": "b"}
        )

        assert [call[2] for call in use_case.calls] == [None, 100]
        assert [call[6] for call in use_case.calls] == [7, 7]

    def test_needs_a_column_or_a_parent(self) -> None:
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), card_url=fake_url)

        with pytest.raises(ToolError, match=r"^Give column_id, parent_id or both\.$"):
            tool.handler(FakeAgent(), {"title": "Lost", "event_id": "e"})

        assert use_case.calls == []

    def test_passes_a_column_name_with_its_board(self) -> None:
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), card_url=fake_url)

        tool.handler(
            FakeAgent(id=12, workspace_id=3),
            {"board_id": 1, "column_name": "backlog", "title": "A", "event_id": "e"},
        )

        assert use_case.calls == [(12, 3, ColumnName("backlog"), "A", "", "e", None, 1)]

    def test_refuses_both_column_id_and_column_name(self) -> None:
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), card_url=fake_url)

        with pytest.raises(ToolError, match=r"^Give exactly one of column_id or column_name\.$"):
            tool.handler(FakeAgent(), {**ARGUMENTS, "column_name": "Backlog", "board_id": 1})

        assert use_case.calls == []

    @pytest.mark.parametrize("missing", ["title", "event_id"])
    def test_requires(self, missing: str) -> None:
        tool = create_task.build(FakeCreateTask(), (FakeDomainError,))
        arguments = {name: value for name, value in ARGUMENTS.items() if name != missing}

        with pytest.raises(InvalidArguments, match=f"'{missing}' is required"):
            validate_arguments(tool.input_schema, arguments)


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTaskOnTheRealUseCase:
    @pytest.fixture
    def board(self) -> "Board":
        return create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))

    @pytest.fixture
    def todo(self, board: "Board") -> "Column":
        return list_columns.execute(board.workspace_id, board.id)[0]

    @pytest.fixture
    def coder(self, board: "Board") -> "Agent":
        return AgentFactory.create(workspace_id=board.workspace_id, name="Coder")

    def _titles(self, board: "Board") -> list[str]:
        return [task.title for task in list_tasks.execute(board.workspace_id, board.id)]

    def test_creates_the_task_at_the_bottom_of_the_column(
        self, board: "Board", todo: "Column", coder: "Agent"
    ) -> None:
        TaskFactory.create(column=todo, title="Existing", position=0)

        result = create_task.TOOL.handler(
            coder,
            {
                "column_id": todo.pk,
                "title": " Call Acme ",
                "description": "Today",
                "event_id": "e1",
            },
        )

        assert result["task"] == {
            "id": result["task"]["id"],
            "key": "S1",
            "title": "Call Acme",
            "description": "Today",
            "column_id": todo.pk,
            "position": 1,
            "archived": False,
            "parent_id": None,
            "url": public_url(f"/b/{board.id}-sales/t/{result['task']['id']}-s1-call-acme/"),
        }
        assert self._titles(board) == ["Existing", "Call Acme"]

    def test_replay_with_the_same_event_id_creates_one_task(
        self, board: "Board", todo: "Column", coder: "Agent"
    ) -> None:
        arguments = {"column_id": todo.pk, "title": "Call Acme", "event_id": "e1"}

        first = create_task.TOOL.handler(coder, arguments)
        second = create_task.TOOL.handler(coder, arguments)

        assert second == first
        assert self._titles(board) == ["Call Acme"]

    def test_another_event_id_or_another_agent_creates_another_task(
        self, board: "Board", todo: "Column", coder: "Agent"
    ) -> None:
        reviewer = AgentFactory.create(workspace_id=board.workspace_id, name="Reviewer")

        create_task.TOOL.handler(coder, {"column_id": todo.pk, "title": "A", "event_id": "e1"})
        create_task.TOOL.handler(coder, {"column_id": todo.pk, "title": "B", "event_id": "e2"})
        create_task.TOOL.handler(reviewer, {"column_id": todo.pk, "title": "C", "event_id": "e1"})

        assert self._titles(board) == ["A", "B", "C"]

    def test_a_failed_call_does_not_use_up_its_event_id(
        self, board: "Board", todo: "Column", coder: "Agent"
    ) -> None:
        with pytest.raises(ToolError, match=r"title"):
            create_task.TOOL.handler(coder, {"column_id": todo.pk, "title": "  ", "event_id": "e1"})

        create_task.TOOL.handler(coder, {"column_id": todo.pk, "title": "Fixed", "event_id": "e1"})

        assert self._titles(board) == ["Fixed"]

    def test_an_invalid_mention_is_a_tool_error_that_creates_nothing(
        self, board: "Board", todo: "Column", coder: "Agent"
    ) -> None:
        # K115: not transient (a ToolError), so the agent fixes the mention.
        stranger = AgentFactory.create(board=BoardFactory.create())
        arguments = {
            "column_id": todo.pk,
            "title": "Spec",
            "description": f"For @[Stranger](agent:{stranger.pk})",
            "event_id": "e1",
        }

        with pytest.raises(ToolError, match=rf"^Cannot mention agent:{stranger.pk}: "):
            create_task.TOOL.handler(coder, arguments)

        assert self._titles(board) == []

    def test_replay_by_column_name_creates_one_task_in_that_column(
        self, board: "Board", coder: "Agent"
    ) -> None:
        doing = list_columns.execute(board.workspace_id, board.id)[1]
        arguments = {
            "board_id": board.id,
            "column_name": "doing",
            "title": "Call Acme",
            "event_id": "e1",
        }

        first = create_task.TOOL.handler(coder, arguments)
        second = create_task.TOOL.handler(coder, arguments)

        assert second == first
        assert first["task"]["column_id"] == doing.pk
        assert self._titles(board) == ["Call Acme"]

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"column_name": "Doing"}, r"^column_name needs board_id or parent_id\.$"),
            ({"column_id": 0, "board_id": 0}, r"^board_id is only used with column_name\.$"),
        ],
    )
    def test_board_id_goes_with_column_name_only(
        self,
        board: "Board",
        todo: "Column",
        coder: "Agent",
        arguments: dict[str, object],
        message: str,
    ) -> None:
        ids = {"column_id": todo.pk, "board_id": board.id}
        arguments = {name: ids.get(name, value) for name, value in arguments.items()}

        with pytest.raises(ToolError, match=message):
            create_task.TOOL.handler(coder, {**arguments, "title": "X", "event_id": "e1"})

        assert self._titles(board) == []

    def test_rejects_a_column_of_another_workspace(self, coder: "Agent") -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        column = list_columns.execute(theirs.workspace_id, theirs.id)[0]

        with pytest.raises(ToolError, match=r"^Column not found\.$"):
            create_task.TOOL.handler(
                coder, {"column_id": column.pk, "title": "X", "event_id": "e1"}
            )

    @pytest.mark.parametrize(
        ("event_id", "message"),
        [("   ", "^event_id is required\\.$"), ("e" * 101, "^event_id must be at most 100")],
    )
    def test_rejects_an_invalid_event_id(
        self, board: "Board", todo: "Column", coder: "Agent", event_id: str, message: str
    ) -> None:
        with pytest.raises(ToolError, match=message):
            create_task.TOOL.handler(
                coder, {"column_id": todo.pk, "title": "X", "event_id": event_id}
            )

        assert self._titles(board) == []

    def test_is_registered(self) -> None:
        assert TOOLS["create_task"] is create_task.TOOL


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateSubtaskOnTheRealUseCase:
    def test_creates_the_subtask_in_the_parents_column(self) -> None:
        family = a_family()
        dev = AgentFactory.create(workspace_id=family.workspace_id)

        result = create_task.TOOL.handler(
            dev, {"title": "K54.1", "parent_id": family.parent.pk, "event_id": "sub-1"}
        )

        assert (result["task"]["column_id"], result["task"]["parent_id"]) == (
            family.todo.pk,
            family.parent.pk,
        )

    def test_replay_creates_one_subtask(self) -> None:
        family = a_family()
        dev = AgentFactory.create(workspace_id=family.workspace_id)
        arguments = {"title": "K54.1", "parent_id": family.parent.pk, "event_id": "sub-1"}

        first = create_task.TOOL.handler(dev, arguments)
        second = create_task.TOOL.handler(dev, arguments)

        assert first == second
        subtasks = get_task.execute(family.workspace_id, family.parent.pk).subtasks
        assert [s.id for s in subtasks] == [first["task"]["id"]]

    def test_a_broken_rule_is_a_tool_error(self) -> None:
        family = a_family()
        dev = AgentFactory.create(workspace_id=family.workspace_id)
        child = family.subtask("K54.1", family.doing)

        with pytest.raises(ToolError, match="subtask itself"):
            create_task.TOOL.handler(
                dev, {"title": "K54.1.1", "parent_id": child.pk, "event_id": "deep-1"}
            )


@pytest.mark.unit
class TestCreateTaskWithAssigneeAndTags:
    """K178: the optional assignee and tag_ids reach the use case, and only
    a call that uses them gets the assignees and tags back."""

    def test_without_them_passes_none_and_answers_as_before(self) -> None:
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), fake_card, card_url=fake_url)

        result = tool.handler(FakeAgent(id=12, workspace_id=3), ARGUMENTS)

        assert use_case.extras == [(None, ())]
        assert set(result["task"]) == {
            "id", "key", "title", "description", "column_id", "position", "archived", "parent_id",
            "url",
        }  # fmt: skip

    @pytest.mark.parametrize(
        ("arguments", "assignee", "tag_ids"),
        [
            ({"assignee_agent_id": 7}, Actor.agent(7), ()),
            ({"assignee_person_id": 8}, Actor.person(8), ()),
            ({"tag_ids": [5, 4, 5]}, None, (5, 4, 5)),
        ],
        ids=["agent", "person", "tags"],
    )
    def test_passes_them_and_answers_with_the_assignees_and_tags(
        self, arguments: JSONObject, assignee: Actor | None, tag_ids: tuple[int, ...]
    ) -> None:
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), fake_card, card_url=fake_url)

        result = tool.handler(FakeAgent(id=12, workspace_id=3), {**ARGUMENTS, **arguments})

        assert use_case.extras == [(assignee, tag_ids)]
        assert (result["task"]["assignees"], result["task"]["tags"]) == ([{"read": (3, 1)}], [])

    def test_refuses_an_agent_and_a_person(self) -> None:
        use_case = FakeCreateTask()
        tool = create_task.build(use_case, (FakeDomainError,), fake_card, card_url=fake_url)
        both = {**ARGUMENTS, "assignee_agent_id": 7, "assignee_person_id": 8}

        with pytest.raises(
            ToolError, match=r"^Give at most one of assignee_agent_id or assignee_person_id\.$"
        ):
            tool.handler(FakeAgent(id=12, workspace_id=3), both)

        assert use_case.calls == []


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTaskWithAssigneeAndTagsOnTheRealUseCase:
    def test_replay_answers_the_task_with_its_assignee_and_tags(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        todo = list_columns.execute(board.workspace_id, board.id)[0]
        dev = AgentFactory.create(board=board, name="Dev")
        coder = AgentFactory.create(board=board, name="Coder")
        tag = create_tag.execute(board.workspace_id, board.id, "P0", "red", actor=a_person())
        arguments = {
            "column_id": todo.pk,
            "title": "Call Acme",
            "event_id": "e1",
            "assignee_agent_id": coder.id,
            "tag_ids": [tag.id],
        }

        first = create_task.TOOL.handler(dev, arguments)
        second = create_task.TOOL.handler(dev, arguments)

        assert second == first
        assert first["task"]["assignees"] == [{"kind": "agent", "id": coder.id, "name": "Coder"}]
        assert first["task"]["tags"] == [{"id": tag.id, "name": "P0", "color": "red"}]
        assert [t.title for t in list_tasks.execute(board.workspace_id, board.id)] == ["Call Acme"]

    def test_a_tag_of_another_board_is_a_tool_error_and_creates_nothing(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        todo = list_columns.execute(board.workspace_id, board.id)[0]
        other = create_board.execute(board.workspace_id, BoardData(name="Ops"))
        foreign = create_tag.execute(board.workspace_id, other.id, "Q4", "teal", actor=a_person())
        dev = AgentFactory.create(board=board)

        with pytest.raises(ToolError, match=r"^tag_not_on_board$"):
            create_task.TOOL.handler(
                dev,
                {"column_id": todo.pk, "title": "X", "event_id": "e1", "tag_ids": [foreign.id]},
            )

        assert list_tasks.execute(board.workspace_id, board.id) == []
