from typing import TYPE_CHECKING

import pytest
from django.utils import timezone

from apps.agents.factories import AgentFactory
from apps.boards.domain.access import BoardVisibility
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.add_comment import TOOL
from apps.mcp.tools.base import ToolError
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import list_activity
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _caller(task: "Task", name: str = "Coder") -> FakeAgent:
    workspace_id = task.column.board.workspace_id
    agent = AgentFactory.create(workspace_id=workspace_id, name=name)
    return FakeAgent(id=agent.id, name=name, workspace_id=workspace_id)


def _texts(task: "Task") -> list[str]:
    return [e.text for e in list_activity.execute(task.column.board.workspace_id, task.id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestAddComment:
    def test_comments_as_the_calling_agent(self, task: "Task") -> None:
        coder = _caller(task)

        result = TOOL.handler(
            coder, {"task_id": task.id, "text": "PR opened\n#12", "event_id": "c1"}
        )

        entry = result["activity"]
        assert (entry["kind"], entry["actor"], entry["text"], entry["payload"]) == (
            "comment",
            {"kind": "agent", "id": coder.id, "name": "Coder"},
            "PR opened\n#12",
            {},
        )
        assert _texts(task) == ["PR opened\n#12"]

    def test_replay_returns_the_first_comment_and_adds_none(self, task: "Task") -> None:
        coder = _caller(task)
        arguments = {"task_id": task.id, "text": "PR opened", "event_id": "c1"}

        first = TOOL.handler(coder, arguments)
        second = TOOL.handler(coder, arguments)

        assert second == first
        assert _texts(task) == ["PR opened"]

    def test_an_empty_comment_is_a_tool_error(self, task: "Task") -> None:
        with pytest.raises(ToolError, match=r"^A comment needs some text\.$"):
            TOOL.handler(_caller(task), {"task_id": task.id, "text": "  ", "event_id": "c1"})

        assert _texts(task) == []

    def test_takes_15000_characters_and_refuses_15001(self, task: "Task") -> None:
        coder = _caller(task)

        TOOL.handler(coder, {"task_id": task.id, "text": "x" * 15000, "event_id": "c1"})
        with pytest.raises(ToolError, match=r"^A comment must be at most 15000 characters\.$"):
            TOOL.handler(coder, {"task_id": task.id, "text": "y" * 15001, "event_id": "c2"})

        assert _texts(task) == ["x" * 15000]

    def test_the_text_description_names_the_limit(self) -> None:
        text = TOOL.input_schema["properties"]["text"]

        assert text["description"] == "Free text, up to 15000 characters; line breaks are kept."

    def test_a_nul_is_a_tool_error_that_leaves_the_event_id_unused(self, task: "Task") -> None:
        coder = _caller(task)

        with pytest.raises(ToolError, match=r"^A comment cannot contain a NUL character\.$"):
            TOOL.handler(coder, {"task_id": task.id, "text": "a\x00b", "event_id": "c1"})
        assert _texts(task) == []

        TOOL.handler(coder, {"task_id": task.id, "text": "ab", "event_id": "c1"})
        assert _texts(task) == ["ab"]

    def test_records_the_mentions_it_makes(self, task: "Task") -> None:
        coder = _caller(task)
        text = f"cc @[Coder](agent:{coder.id})"

        result = TOOL.handler(coder, {"task_id": task.id, "text": text, "event_id": "c1"})

        assert result["activity"]["payload"] == {"mentions": [{"kind": "agent", "id": coder.id}]}

    def test_an_invalid_mention_is_a_tool_error_that_leaves_the_event_id_unused(
        self, task: "Task"
    ) -> None:
        # K115: not transient (a ToolError), so the agent fixes the mention.
        coder = _caller(task)
        archived = AgentFactory.create(board=task.column.board, archived_at=timezone.now())
        text = f"cc @[Gone](agent:{archived.pk})"

        with pytest.raises(ToolError, match=rf"^Cannot mention agent:{archived.pk}: "):
            TOOL.handler(coder, {"task_id": task.id, "text": text, "event_id": "c1"})
        assert _texts(task) == []

        TOOL.handler(coder, {"task_id": task.id, "text": "cc nobody", "event_id": "c1"})
        assert _texts(task) == ["cc nobody"]

    def test_replay_of_a_mention_of_someone_without_access_is_refused_each_time(
        self, db: None
    ) -> None:
        # K412: a person of the workspace who does not open the private
        # board; a retry with the same event_id is refused again, nothing
        # is recorded.
        task = TaskFactory.create(column__board__visibility=BoardVisibility.PRIVATE)
        coder = _caller(task)
        board = task.column.board
        outsider = MembershipFactory.create(workspace_id=board.workspace_id).user_id
        arguments = {"task_id": task.id, "text": f"cc @[Them](person:{outsider})", "event_id": "c1"}

        for _ in range(2):
            with pytest.raises(ToolError, match=rf"^Cannot mention person:{outsider}: "):
                TOOL.handler(coder, arguments)

        assert _texts(task) == []

    def test_a_task_of_another_workspace_is_not_found(self, task: "Task") -> None:
        outsider = FakeAgent(id=AgentFactory.create().id, workspace_id=WorkspaceFactory.create().id)

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            TOOL.handler(outsider, {"task_id": task.id, "text": "Hi", "event_id": "c1"})

    @pytest.mark.parametrize("missing", ["task_id", "text", "event_id"])
    def test_requires_its_arguments(self, missing: str) -> None:
        arguments = {"task_id": 1, "text": "Hi", "event_id": "c1"}
        del arguments[missing]

        with pytest.raises(InvalidArguments, match=f"^'{missing}' is required"):
            validate_arguments(TOOL.input_schema, arguments)
