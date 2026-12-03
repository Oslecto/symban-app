from collections.abc import Iterator
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.mcp._mcp_helpers import agent_session, workspace_session
from apps.mcp.agent import McpSession
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import list_my_inbox
from apps.mcp.tools.base import JSONObject, ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_comment, assign_task, create_task
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.fixture
def settled() -> Iterator[None]:
    """Every entry already past the settling window."""
    with mock.patch("apps.tasks.usecases.list_my_inbox.now") as now:
        now.return_value = timezone.now() + timedelta(days=1)
        yield


@pytest.mark.integration
@pytest.mark.django_db
class TestListMyInbox:
    def setup_method(self) -> None:
        self.workspace = WorkspaceFactory.create()
        board = create_board.execute(self.workspace.pk, BoardData(name="Sales"))
        self.agent = AgentFactory.create(board=board)
        column = list_columns.execute(self.workspace.pk, board.id)[0]
        self.person = a_person()
        self.task = create_task.execute(
            self.workspace.pk, column.id, TaskData(title="Call"), actor=self.person
        )
        assign_task.execute(
            self.workspace.pk, self.task.id, Actor.agent(self.agent.pk), actor=self.person
        )

    def test_an_agent_token_reads_its_own_inbox(self, settled: None) -> None:
        comment = add_comment.execute(self.workspace.pk, self.task.id, "Go", actor=self.person)

        result = list_my_inbox.TOOL.handler(agent_session(self.agent), {"since": 0})

        assert [item["kind"] for item in result["items"]] == ["assigned", "comment"]
        item = result["items"][1]
        actor = item.pop("actor")
        assert (actor["kind"], actor["id"]) == ("person", self.person.id)
        assert item == {
            "id": comment.id,
            "kind": "comment",
            "task": {"id": self.task.id, "key": "S1", "title": "Call"},
            "text": "Go",
            "text_truncated": False,
            "created_at": comment.created_at.isoformat(),
        }
        assert result["cursor"] == comment.id
        assert result["has_more"] is False

    def test_a_comment_mentioning_the_agent_is_one_mention_item(self, settled: None) -> None:
        text = f"@[Bot](agent:{self.agent.pk}) look"
        comment = add_comment.execute(self.workspace.pk, self.task.id, text, actor=self.person)

        result = list_my_inbox.TOOL.handler(agent_session(self.agent), {"since": 0})

        item = result["items"][1]
        actor = item.pop("actor")
        assert (actor["kind"], actor["id"]) == ("person", self.person.id)
        assert [i["kind"] for i in result["items"]] == ["assigned", "mention"]
        assert item == {
            "id": comment.id,
            "kind": "mention",
            "task": {"id": self.task.id, "key": "S1", "title": "Call"},
            "text": text,
            "text_truncated": False,
            "created_at": comment.created_at.isoformat(),
        }

    def test_a_workspace_token_names_the_agent(self, settled: None) -> None:
        session = workspace_session(workspace_id=self.workspace.pk)

        result = list_my_inbox.TOOL.handler(session, {"agent_id": self.agent.pk, "since": 0})

        assert [item["kind"] for item in result["items"]] == ["assigned"]

    def test_a_workspace_token_without_agent_id_is_refused(self) -> None:
        session = workspace_session(workspace_id=self.workspace.pk)

        with pytest.raises(ToolError, match="agent_id is required with a workspace token"):
            list_my_inbox.TOOL.handler(session, {"since": 0})

    def test_without_since_it_starts_from_now(self, settled: None) -> None:
        comment = add_comment.execute(self.workspace.pk, self.task.id, "Go", actor=self.person)

        result = list_my_inbox.TOOL.handler(agent_session(self.agent), {})

        assert result["items"] == []
        assert result["cursor"] == comment.id

    def test_another_workspaces_agent_is_not_found(self) -> None:
        foreign = AgentFactory.create()
        session = workspace_session(workspace_id=self.workspace.pk)

        with pytest.raises(
            ToolError, match=f"agent_id {foreign.pk} is not an agent of your workspace"
        ):
            list_my_inbox.TOOL.handler(session, {"agent_id": foreign.pk, "since": 0})

    def test_a_workspace_token_without_agent_id_is_told_about_all_agents(self) -> None:
        session = workspace_session(workspace_id=self.workspace.pk)

        with pytest.raises(ToolError, match="or all_agents: true with board_id"):
            list_my_inbox.TOOL.handler(session, {"since": 0})

    def test_a_board_narrows_one_agents_inbox(self, settled: None) -> None:
        other = create_board.execute(self.workspace.pk, BoardData(name="Ops"))

        result = list_my_inbox.TOOL.handler(
            agent_session(self.agent), {"since": 0, "board_id": other.id}
        )

        assert result == {"items": [], "cursor": 0, "has_more": False}

    def test_is_registered_and_bounds_limit(self) -> None:
        assert TOOLS["list_my_inbox"] is list_my_inbox.TOOL
        with pytest.raises(InvalidArguments):
            validate_arguments(list_my_inbox.TOOL.input_schema, {"limit": 201})


@pytest.fixture
def all_settled() -> Iterator[None]:
    """Every entry already past the settling window, for every agent's inbox."""
    with mock.patch("apps.tasks.usecases.list_agents_inbox.now") as now:
        now.return_value = timezone.now() + timedelta(days=1)
        yield


@pytest.mark.integration
@pytest.mark.django_db
class TestEveryAgentsInbox:
    def setup_method(self) -> None:
        self.workspace = WorkspaceFactory.create()
        self.board = create_board.execute(self.workspace.pk, BoardData(name="Sales"))
        self.coordinator = AgentFactory.create(board=self.board)
        self.worker = AgentFactory.create(board=self.board)
        column = list_columns.execute(self.workspace.pk, self.board.id)[0]
        self.person = a_person()
        self.task = create_task.execute(
            self.workspace.pk, column.id, TaskData(title="Call"), actor=self.person
        )
        assign_task.execute(
            self.workspace.pk, self.task.id, Actor.agent(self.worker.pk), actor=self.person
        )

    def head(self) -> int:
        """The cursor of now, as a first call without since returns it."""
        cursor: int = self.read(agent_session(self.coordinator))["cursor"]
        return cursor

    def read(self, session: McpSession, **arguments: object) -> JSONObject:
        return list_my_inbox.TOOL.handler(
            session, {"all_agents": True, "board_id": self.board.id, **arguments}
        )

    def test_lists_an_entry_once_with_each_agent_and_its_kind(self, all_settled: None) -> None:
        since = self.head()
        text = f"@[Coord](agent:{self.coordinator.pk}) help"
        comment = add_comment.execute(self.workspace.pk, self.task.id, text, actor=self.person)

        result = self.read(workspace_session(workspace_id=self.workspace.pk), since=since)

        (item,) = result["items"]
        actor = item.pop("actor")
        assert (actor["kind"], actor["id"]) == ("person", self.person.id)
        assert item == {
            "id": comment.id,
            "for_agents": [
                {"agent_id": self.coordinator.pk, "kind": "mention"},
                {"agent_id": self.worker.pk, "kind": "comment"},
            ],
            "task": {"id": self.task.id, "key": "S1", "title": "Call"},
            "text": text,
            "text_truncated": False,
            "created_at": comment.created_at.isoformat(),
        }
        assert (result["cursor"], result["has_more"]) == (comment.id, False)

    def test_an_agent_token_reads_every_agent_too(self, all_settled: None) -> None:
        since = self.head()
        add_comment.execute(self.workspace.pk, self.task.id, "Go", actor=self.person)

        result = self.read(agent_session(self.coordinator), since=since)

        assert [item["for_agents"] for item in result["items"]] == [
            [{"agent_id": self.worker.pk, "kind": "comment"}]
        ]

    def test_board_id_is_required(self) -> None:
        with pytest.raises(ToolError, match="board_id is required with all_agents"):
            list_my_inbox.TOOL.handler(agent_session(self.coordinator), {"all_agents": True})

    def test_agent_id_and_all_agents_together_are_refused(self) -> None:
        with pytest.raises(ToolError, match="agent_id or all_agents, not both"):
            self.read(agent_session(self.coordinator), agent_id=self.worker.pk)

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        foreign = create_board.execute(WorkspaceFactory.create().pk, BoardData(name="Ops"))

        with pytest.raises(ToolError, match=f"Board {foreign.id} not found"):
            list_my_inbox.TOOL.handler(
                agent_session(self.coordinator), {"all_agents": True, "board_id": foreign.id}
            )

    def test_replay_reading_twice_returns_the_same_items(self, all_settled: None) -> None:
        since = self.head()
        add_comment.execute(self.workspace.pk, self.task.id, "Once", actor=self.person)
        session = agent_session(self.coordinator)

        first = self.read(session, since=since)

        assert self.read(session, since=since) == first
        assert len(first["items"]) == 1
