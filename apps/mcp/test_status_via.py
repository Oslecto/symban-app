"""K240: an agent's status set through a workspace connection says whose
it is, over the real /mcp, in get_task, get_board and get_board_summary."""

import itertools
import json
from typing import Any

import pytest
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.usecases import issue_workspace_token
from apps.boards._column_helpers import new_board
from apps.oauth.factories import access_token, oauth_connection
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import assign_task, create_task
from apps.workspaces.factories import MembershipFactory, a_person

JSONObject = dict[str, Any]
BASE = "https://kanban.example.com"
_ids = itertools.count(1)


@pytest.fixture(autouse=True)
def public_base_url(settings: Any) -> None:
    # OAuth on /mcp needs its issuer and resource (as in apps/oauth/test_flow.py).
    settings.PUBLIC_BASE_URL = BASE
    settings.OAUTH2_PROVIDER = {**settings.OAUTH2_PROVIDER, "OIDC_ISS_ENDPOINT": BASE}
    settings.OAUTH2_PROVIDER["OAUTH2_PROTECTED_RESOURCE_IDENTIFIER"] = f"{BASE}/mcp"


def _tool(client: Client, token: str, tool: str, arguments: JSONObject) -> JSONObject:
    params = {"name": tool, "arguments": arguments}
    call = {"jsonrpc": "2.0", "id": next(_ids), "method": "tools/call", "params": params}
    response = client.post(
        "/mcp",
        data=json.dumps(call),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )
    result: JSONObject = response.json()["result"]
    assert result["isError"] is False, result
    content: JSONObject = result["structuredContent"]
    return content


class Card:
    """A task on a new board with one agent of the board assigned."""

    def __init__(self) -> None:
        self.workspace_id, self.board_id, (todo, _, _) = new_board()
        self.task = create_task.execute(
            self.workspace_id, todo, TaskData(title="A"), actor=a_person()
        )
        self.agent = AgentFactory.create(workspace_id=self.workspace_id)
        agent = Actor.agent(self.agent.id)
        assign_task.execute(self.workspace_id, self.task.id, agent, actor=agent)

    def work(self, client: Client, token: str) -> None:
        _tool(
            client,
            token,
            "set_agent_status",
            {"task_id": self.task.id, "status": "working", "as_agent": self.agent.id},
        )

    def vias(self, client: Client, token: str) -> list[Any]:
        """The agent's `via` as get_task, get_board and get_board_summary say it."""
        task = _tool(client, token, "get_task", {"task_id": self.task.id})["task"]
        board = _tool(client, token, "get_board", {"board_id": self.board_id})
        summary = _tool(client, token, "get_board_summary", {"board_id": self.board_id})
        [on_board] = [t for c in board["columns"] for t in c["tasks"] if t["id"] == self.task.id]
        [attention] = summary["attention"]
        return [
            task["assignees"][0]["via"],
            on_board["assignees"][0]["via"],
            attention["agents"][0]["via"],
        ]


@pytest.mark.integration
@pytest.mark.django_db
class TestStatusViaOverMcp:
    def test_an_oauth_connection_names_its_person_everywhere(self, client: Client) -> None:
        card = Card()
        ana = MembershipFactory.create(
            workspace_id=card.workspace_id, user__first_name="Ana", user__last_name="Souza"
        ).user
        token = access_token(oauth_connection(card.workspace_id, ana.pk), resource=[f"{BASE}/mcp"])

        card.work(client, token)

        assert card.vias(client, token) == [{"kind": "person", "name": "Ana Souza"}] * 3

    def test_a_workspace_token_names_its_label_everywhere(self, client: Client) -> None:
        card = Card()
        issued = issue_workspace_token.execute(card.workspace_id, "Claude desktop", a_person())

        card.work(client, issued.raw)

        assert card.vias(client, issued.raw) == [{"kind": "token", "name": "Claude desktop"}] * 3

    def test_replay_keeps_the_first_connection(self, client: Client) -> None:
        card = Card()
        first = issue_workspace_token.execute(card.workspace_id, "Laptop", a_person())
        second = issue_workspace_token.execute(card.workspace_id, "Desktop", a_person())

        card.work(client, first.raw)
        card.work(client, second.raw)

        assert card.vias(client, second.raw) == [{"kind": "token", "name": "Laptop"}] * 3
