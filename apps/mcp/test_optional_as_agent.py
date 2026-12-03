"""K65: as_agent is optional in the workspace writes, create_board and
create_agent. Without it an agent token acts as its own agent, and a
workspace token acts as no agent: the workspace webhook gets `actor: null`
and `change.credential`, and the replay is keyed by the token.

Driven over HTTP (/mcp) with real tokens; the entity, the actor and the
webhook payload are read back from the database, and the last test sends
the delivery through a fake of the HTTP gateway."""

import itertools
import json
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import pytest
from django.test import Client

from apps.agents.factories import AgentFactory
from apps.agents.usecases import generate_agent_token, issue_workspace_token, list_agent_cards
from apps.boards.usecases import list_boards
from apps.dispatches._routing_helpers import Workspace
from apps.dispatches.domain.outcomes import HttpResponse, NoResponse
from apps.dispatches.gateways import webhook_gateway
from apps.mcp.acting import INVALID_AS_AGENT, MISSING_AS_AGENT, UNKNOWN_AS_AGENT

if TYPE_CHECKING:
    from apps.dispatches.models import WebhookDelivery

JSONObject = dict[str, Any]
_ids = itertools.count(1)

BOARD = {"name": "Roadmap", "template": "blank", "event_id": "evt-1"}
AGENT = {"name": "Helper", "color": "violet", "event_id": "evt-1"}


def _post(client: Client, token: str, method: str, params: JSONObject) -> JSONObject:
    message = {"jsonrpc": "2.0", "id": next(_ids), "method": method, "params": params}
    response = client.post(
        "/mcp",
        data=json.dumps(message),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.content
    body: JSONObject = response.json()
    return body


def _call(client: Client, token: str, tool: str, arguments: JSONObject) -> JSONObject:
    result: JSONObject = _post(client, token, "tools/call", {"name": tool, "arguments": arguments})[
        "result"
    ]
    return result


def _ok(client: Client, token: str, tool: str, arguments: JSONObject) -> JSONObject:
    result = _call(client, token, tool, arguments)
    assert result["isError"] is False, result["content"]
    content: JSONObject = result["structuredContent"]
    return content


def _error(client: Client, token: str, tool: str, arguments: JSONObject) -> str:
    result = _call(client, token, tool, arguments)
    assert result["isError"] is True, result
    text: str = result["content"][0]["text"]
    return text


class World:
    """A workspace with its webhook on (manager agent), a Coder agent with
    its own agent token, and a workspace token."""

    def __init__(self) -> None:
        self.ws = Workspace()
        self.ws.turn(on=True)
        self.id = self.ws.id
        self.coder = AgentFactory.create(workspace_id=self.id, name="Coder")
        self.agent_token = generate_agent_token.execute(self.id, self.coder.pk)
        self.workspace_token = issue_workspace_token.execute(self.id, "Claude", self.ws.person)

    def token(self, kind: str) -> str:
        return self.agent_token if kind == "agent_token" else self.workspace_token.raw

    def created(self, event: str) -> list["WebhookDelivery"]:
        return [row for row in self.ws.rows() if row.event == event]

    def boards(self, name: str) -> list[int]:
        return [board.pk for board in list_boards.execute(self.id, name, within=None)]

    def agents(self, name: str) -> list[int]:
        return [card.id for card in list_agent_cards.execute(self.id) if card.name == name]


@pytest.fixture
def world(db: None) -> World:
    return World()


def _actor(row: "WebhookDelivery") -> tuple[str, int] | None:
    actor = row.payload["actor"]
    return None if actor is None else (actor["kind"], actor["id"])


@pytest.mark.integration
@pytest.mark.django_db
class TestWithAnAgentTokenWithoutAsAgent:
    """The token's own agent acts: the same as as_agent=<its own id>."""

    def test_create_board_is_refused_with_no_person_behind_the_token(
        self, client: Client, world: World
    ) -> None:
        # K395.7: an MCP board is private to the credential's person, and an
        # agent token has none.
        message = _error(client, world.agent_token, "create_board", BOARD)

        assert message == "Create the board on the page or from a person's connection."
        assert world.boards("Roadmap") == []
        assert world.created("board.created") == []

    def test_create_agent_acts_as_the_tokens_agent_on_its_board(
        self, client: Client, world: World
    ) -> None:
        agent = _ok(client, world.agent_token, "create_agent", AGENT)["agent"]

        assert world.agents("Helper") == [agent["id"]]
        assert agent["board"]["id"] == world.coder.board_id
        [row] = world.created("agent.created")
        assert _actor(row) == ("agent", world.coder.pk)
        assert "credential" not in row.payload["change"]

    def test_without_and_with_its_own_as_agent_the_event_id_is_the_same_call(
        self, client: Client, world: World
    ) -> None:
        first = _ok(client, world.agent_token, "create_agent", AGENT)
        second = _ok(
            client, world.agent_token, "create_agent", {**AGENT, "as_agent": world.coder.pk}
        )

        assert second == first
        assert world.agents("Helper") == [first["agent"]["id"]]
        assert len(world.created("agent.created")) == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestWithAWorkspaceTokenWithoutAsAgent:
    """No agent acts: actor null, the token named in change.credential."""

    def test_create_board_has_no_actor_and_names_the_token(
        self, client: Client, world: World
    ) -> None:
        board = _ok(client, world.workspace_token.raw, "create_board", BOARD)["board"]

        assert world.boards("Roadmap") == [board["id"]]
        [row] = world.created("board.created")
        assert _actor(row) is None
        assert row.payload["change"]["credential"] == {
            "kind": "workspace_token",
            "id": world.workspace_token.id,
        }

    def test_create_agent_has_no_actor_and_lands_on_the_oldest_board(
        self, client: Client, world: World
    ) -> None:
        agent = _ok(client, world.workspace_token.raw, "create_agent", AGENT)["agent"]

        assert world.agents("Helper") == [agent["id"]]
        assert agent["board"]["id"] == world.ws.task.column.board_id
        [row] = world.created("agent.created")
        assert _actor(row) is None
        assert row.payload["change"]["credential"] == {
            "kind": "workspace_token",
            "id": world.workspace_token.id,
        }

    def test_a_null_as_agent_is_the_same_as_none(self, client: Client, world: World) -> None:
        _ok(client, world.workspace_token.raw, "create_board", {**BOARD, "as_agent": None})

        [row] = world.created("board.created")
        assert _actor(row) is None

    def test_replay_create_board_without_as_agent(self, client: Client, world: World) -> None:
        first = _ok(client, world.workspace_token.raw, "create_board", BOARD)
        second = _ok(client, world.workspace_token.raw, "create_board", BOARD)

        assert second == first
        assert world.boards("Roadmap") == [first["board"]["id"]]
        assert len(world.created("board.created")) == 1

    def test_replay_create_agent_without_as_agent(self, client: Client, world: World) -> None:
        first = _ok(client, world.workspace_token.raw, "create_agent", AGENT)
        second = _ok(client, world.workspace_token.raw, "create_agent", AGENT)

        assert second == first
        assert world.agents("Helper") == [first["agent"]["id"]]
        assert len(world.created("agent.created")) == 1

    def test_two_workspace_tokens_with_the_same_event_id_are_two_calls(
        self, client: Client, world: World
    ) -> None:
        other = issue_workspace_token.execute(world.id, "Desktop", world.ws.person).raw

        first = _ok(client, world.workspace_token.raw, "create_board", BOARD)
        second = _ok(client, other, "create_board", {**BOARD, "name": "Backlog"})

        assert second["board"]["id"] != first["board"]["id"]
        assert world.boards("Backlog") == [second["board"]["id"]]

    def test_the_token_and_an_agent_with_the_same_event_id_are_two_calls(
        self, client: Client, world: World
    ) -> None:
        token = world.workspace_token.raw
        first = _ok(client, token, "create_board", BOARD)
        second = _ok(
            client, token, "create_board", {**BOARD, "name": "Backlog", "as_agent": world.coder.pk}
        )

        assert second["board"]["id"] != first["board"]["id"]
        [_, row] = world.created("board.created")
        assert _actor(row) == ("agent", world.coder.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestAGivenAsAgentIsStillChecked:
    @pytest.mark.parametrize("tool", ["create_board", "create_agent"])
    @pytest.mark.parametrize("bad", [0, -3, "2", True])
    def test_a_malformed_as_agent_is_refused(
        self, client: Client, world: World, tool: str, bad: object
    ) -> None:
        arguments = {**(BOARD if tool == "create_board" else AGENT), "as_agent": bad}

        assert _error(client, world.workspace_token.raw, tool, arguments) == INVALID_AS_AGENT
        assert world.boards("Roadmap") == world.agents("Helper") == []

    @pytest.mark.parametrize("tool", ["create_board", "create_agent"])
    def test_an_unknown_as_agent_is_refused(self, client: Client, world: World, tool: str) -> None:
        arguments = {**(BOARD if tool == "create_board" else AGENT), "as_agent": 999_999}

        message = _error(client, world.agent_token, tool, arguments)

        assert message == UNKNOWN_AS_AGENT.format(agent_id=999_999)
        assert world.boards("Roadmap") == world.agents("Helper") == []

    @pytest.mark.parametrize("kind", ["agent_token", "workspace_token"])
    def test_any_other_write_still_requires_as_agent(
        self, client: Client, world: World, kind: str
    ) -> None:
        arguments = {"task_id": world.ws.task.id, "text": "Hi", "event_id": "c-1"}

        assert _error(client, world.token(kind), "add_comment", arguments) == MISSING_AS_AGENT


@pytest.mark.integration
@pytest.mark.django_db
def test_tools_list_makes_as_agent_optional_only_in_the_workspace_writes(
    client: Client, world: World
) -> None:
    tools = _post(client, world.workspace_token.raw, "tools/list", {})["result"]["tools"]

    optional = {
        tool["name"]
        for tool in tools
        if "as_agent" in tool["inputSchema"].get("properties", {})
        and "as_agent" not in tool["inputSchema"]["required"]
    }
    assert optional == {"create_board", "create_agent"}


class _Endpoint:
    """Stands in for webhook_gateway.post (CLAUDE.md, mock at the gateway):
    keeps every body it is sent and answers 200."""

    def __init__(self) -> None:
        self.bodies: list[JSONObject] = []

    def __call__(
        self, url: str, address: str, body: bytes, headers: dict[str, str]
    ) -> HttpResponse | NoResponse:
        self.bodies.append(json.loads(body))
        return HttpResponse(status_code=200)


@pytest.fixture
def endpoint(
    monkeypatch: pytest.MonkeyPatch, fake_dns: dict[str, list[str]]
) -> Iterator[_Endpoint]:
    endpoint = _Endpoint()
    monkeypatch.setattr(webhook_gateway, "post", endpoint)
    yield endpoint


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_the_manager_webhook_receives_the_actor_and_the_credential(
    client: Client, endpoint: _Endpoint
) -> None:
    # transaction=True: the delivery is enqueued on commit and, with the dev
    # settings' sync django-q, POSTed inline to the fake gateway.
    world = World()

    _ok(client, world.workspace_token.raw, "create_board", BOARD)
    _ok(client, world.agent_token, "create_agent", AGENT)

    sent = {body["event"]: body for body in endpoint.bodies}
    assert sent["board.created"]["actor"] is None
    assert sent["board.created"]["change"]["credential"] == {
        "kind": "workspace_token",
        "id": world.workspace_token.id,
    }
    assert sent["agent.created"]["actor"] == {
        "kind": "agent",
        "id": world.coder.pk,
        "name": "Coder",
    }
    assert "credential" not in sent["agent.created"]["change"]


@pytest.mark.integration
@pytest.mark.django_db
def test_the_server_instructions_say_as_agent_is_optional_there(
    client: Client, world: World
) -> None:
    result = _post(client, world.agent_token, "initialize", {"protocolVersion": "2025-11-25"})

    assert (
        "Except create_board and create_agent: as_agent optional (without it an agent "
        "token acts as its own agent, a workspace token as no agent), and an agent of any "
        "board will do."
    ) in result["result"]["instructions"]
