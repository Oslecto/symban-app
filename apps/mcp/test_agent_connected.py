"""K209: the MCP server records an agent's connection (analytics
agent_connected) on the first call that names it: an agent token, a write's
as_agent or whoami's agent_id. A call that names no agent records nothing.

Over HTTP with real tokens; analytics is off here, so what shows is the
milestone, which is recorded either way (the event itself is
apps/analytics/usecases/test_record_agent_connected.py).
"""

import json
from typing import Any

import pytest
from django.test import Client

from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent, generate_agent_token, issue_workspace_token
from apps.analytics.models import Milestone
from apps.boards._column_helpers import new_board
from apps.workspaces.factories import a_person

PING = {"jsonrpc": "2.0", "id": 1, "method": "ping"}


def _rpc(client: Client, token: str, body: dict[str, Any]) -> dict[str, Any]:
    """Any: a JSON-RPC answer."""
    response = client.post(
        "/mcp",
        data=json.dumps(body),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.content
    answer: dict[str, Any] = response.json()
    return answer


def _tool(client: Client, token: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    params = {"name": name, "arguments": arguments}
    result: dict[str, Any] = _rpc(
        client, token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    )["result"]
    return result


def _connected() -> set[int]:
    return set(
        Milestone.objects.filter(kind="agent_connected").values_list("subject_id", flat=True)
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentConnected:
    @pytest.fixture
    def board(self) -> tuple[int, int]:
        """(workspace id, the board's first column id)."""
        workspace_id, _, columns = new_board()
        return workspace_id, columns[0]

    def _workspace_token(self, workspace_id: int) -> str:
        return issue_workspace_token.execute(workspace_id, "Claude", a_person()).raw

    def test_an_agent_token_connects_its_agent_on_any_call(
        self, client: Client, board: tuple[int, int]
    ) -> None:
        agent = AgentFactory.create(workspace_id=board[0])

        _rpc(client, generate_agent_token.execute(board[0], agent.id), PING)

        assert _connected() == {agent.id}

    def test_a_workspace_token_connects_nobody_until_a_call_names_an_agent(
        self, client: Client, board: tuple[int, int]
    ) -> None:
        AgentFactory.create(workspace_id=board[0])
        token = self._workspace_token(board[0])

        _rpc(client, token, PING)
        _tool(client, token, "whoami", {})
        _tool(client, token, "list_agents", {})

        assert _connected() == set()

    def test_whoami_with_agent_id_connects_that_agent(
        self, client: Client, board: tuple[int, int]
    ) -> None:
        agent = AgentFactory.create(workspace_id=board[0])

        result = _tool(client, self._workspace_token(board[0]), "whoami", {"agent_id": agent.id})

        assert result["isError"] is False
        assert _connected() == {agent.id}

    def test_a_write_connects_its_as_agent(self, client: Client, board: tuple[int, int]) -> None:
        agent = AgentFactory.create(workspace_id=board[0])

        result = _tool(
            client,
            self._workspace_token(board[0]),
            "create_task",
            {"column_id": board[1], "title": "T", "event_id": "e1", "as_agent": agent.id},
        )

        assert result["isError"] is False, result["content"]
        assert _connected() == {agent.id}

    def test_an_unknown_as_agent_connects_nobody(
        self, client: Client, board: tuple[int, int]
    ) -> None:
        stranger = AgentFactory.create()  # of another workspace

        result = _tool(
            client,
            self._workspace_token(board[0]),
            "create_task",
            {"column_id": board[1], "title": "T", "event_id": "e1", "as_agent": stranger.id},
        )

        assert result["isError"] is True
        assert _connected() == set()

    def test_whoami_of_another_workspaces_agent_connects_nobody(
        self, client: Client, board: tuple[int, int]
    ) -> None:
        stranger = AgentFactory.create()

        result = _tool(client, self._workspace_token(board[0]), "whoami", {"agent_id": stranger.id})

        assert result["isError"] is True
        assert _connected() == set()

    def test_whoami_of_an_archived_agent_connects_nobody(
        self, client: Client, board: tuple[int, int]
    ) -> None:
        # It cannot act (as_agent refuses it), so it is not connecting.
        agent = AgentFactory.create(workspace_id=board[0])
        archive_agent.execute(board[0], agent.id, actor=a_person())

        result = _tool(client, self._workspace_token(board[0]), "whoami", {"agent_id": agent.id})

        assert result["structuredContent"]["acting_as"]["archived"] is True
        assert _connected() == set()
