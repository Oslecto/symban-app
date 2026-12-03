"""End-to-end agent scenario (#28): a person and an agent working one task
together, each through their own entry point.

- The person uses the UI: real views through Django's test client, signed in.
- The agent uses MCP: JSON-RPC over HTTP to /mcp with the workspace token
  the agents page showed once (K64: the only kind the page issues), acting
  as its agent through `as_agent`. It never touches a use case directly.
- The agent's webhook endpoint is the only fake, at the gateway (CLAUDE.md,
  "Mock policy"): it records each signed POST.

transaction=True: every request really commits, so the webhook is enqueued
on commit and the django-q worker runs it (inline under the dev settings'
`sync`), as in production.
"""

import hashlib
import hmac
import itertools
import json
from dataclasses import dataclass, field

import pytest
from django.test import Client

from apps.dispatches.domain.outcomes import HttpResponse, NoResponse
from apps.dispatches.gateways import webhook_gateway
from apps.mcp.tools.base import JSONObject
from apps.workspaces.factories import UserFactory

HOOK_URL = "https://coder.example/hook"


@dataclass
class AgentEndpoint:
    """The agent's webhook receiver: records (headers, raw body) per POST."""

    received: list[tuple[dict[str, str], bytes]] = field(default_factory=list)

    def __call__(
        self, url: str, address: str, body: bytes, headers: dict[str, str]
    ) -> HttpResponse | NoResponse:
        assert url == HOOK_URL
        self.received.append((headers, body))
        return HttpResponse(200)


class Person:
    """A signed-in person, clicking through the UI."""

    def __init__(self) -> None:
        self.user = UserFactory.create(first_name="Ana", last_name="Lima")
        self.client = Client()
        self.client.force_login(self.user)

    def create_board(self, name: str, template: str) -> None:
        response = self.client.post("/boards/new/", {"name": name, "template": template})
        assert response.status_code == 302, response.content

    def create_agent(self, name: str) -> int:
        """The new agent's id: the board's New agent goes on to its page
        (K409.2), /b/<board>/settings/agents/<id>/."""
        board = self.user.membership.workspace.boards.get()
        response = self.client.post(
            f"/b/{board.id}/settings/agents/", {"name": name, "color": "orange"}
        )
        assert response.status_code == 302, response.content
        return int(response["Location"].rstrip("/").rsplit("/", 1)[1])

    def issue_workspace_token(self, label: str) -> str:
        """The Authorization header value it is shown once, as the person
        would copy it into the MCP client."""
        response = self.client.post("/agents/workspace-tokens/", {"label": label})
        assert response.status_code == 201, response.content
        return str(response.context["new_workspace_token"]["header_value"])

    def set_webhook(self, agent_id: int, url: str) -> str:
        """The signing secret. The webhook form is hidden since K64; its view
        stays routed until K72 decides, and is the only way to set one."""
        response = self.client.post(f"/agents/{agent_id}/webhook/", {"webhook_url": url})
        assert response.status_code == 200, response.content
        return str(response.context["new_secret"])

    def waiting_questions(self) -> list[str]:
        # The top bar's "Waiting on you" list for the open board (K161).
        response = self.client.get("/boards/", follow=True)
        assert response.status_code == 200
        return [task.request.question for task in response.context["waiting"].here]

    def approve(self, request_id: int, note: str) -> None:
        response = self.client.post(
            f"/approvals/{request_id}/answer/", {"action": "approve", "text": note}
        )
        assert response.status_code == 302, response.content


class Agent:
    """An agent runtime speaking MCP over HTTP with its connection's token."""

    def __init__(self, authorization: str) -> None:
        self.client = Client()
        self.authorization = authorization
        self.ids = itertools.count(1)

    def call(self, tool: str, **arguments: object) -> JSONObject:
        request = {
            "jsonrpc": "2.0",
            "id": next(self.ids),
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        response = self.client.post(
            "/mcp",
            data=json.dumps(request),
            content_type="application/json",
            headers={"Authorization": self.authorization},
        )
        assert response.status_code == 200, response.content
        body = response.json()
        assert "error" not in body, body["error"]
        result = body["result"]
        assert result["isError"] is False, result["content"]
        content: JSONObject = result["structuredContent"]
        return content


def _signature_is_valid(secret: str, headers: dict[str, str], body: bytes) -> bool:
    """The check docs/webhooks.md tells agents to run."""
    signed = headers["X-Symban-Timestamp"].encode() + b"." + body
    expected = "sha256=" + hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(headers["X-Symban-Signature"], expected)


@pytest.fixture
def endpoint(monkeypatch: pytest.MonkeyPatch, fake_dns: dict[str, list[str]]) -> AgentEndpoint:
    """The agent's endpoint, behind DNS that resolves it to a public address."""
    endpoint = AgentEndpoint()
    monkeypatch.setattr(webhook_gateway, "post", endpoint)
    return endpoint


@pytest.fixture
def ana(transactional_db: None) -> Person:
    return Person()


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_agent_and_person_take_a_task_to_done(ana: Person, endpoint: AgentEndpoint) -> None:
    # The person sets things up in the UI: a board, an agent, a workspace
    # connection, and the agent's webhook.
    ana.create_board("Launch", template="blank")
    agent_id = ana.create_agent("Coder")
    coder = Agent(ana.issue_workspace_token("Coder runtime"))
    secret = ana.set_webhook(agent_id, HOOK_URL)

    # The agent finds who it acts as, the board and its columns.
    assert coder.call("whoami", agent_id=agent_id)["acting_as"]["id"] == agent_id
    boards = coder.call("list_boards")["boards"]
    assert [b["name"] for b in boards] == ["Launch"]
    board = coder.call("get_board", board_id=boards[0]["id"])
    columns = {c["name"]: c["id"] for c in board["columns"]}
    assert list(columns) == ["To do", "In progress", "Done"]

    # It creates a task, takes it and starts working.
    # Every write names the agent it acts as (K31.2).
    task = coder.call(
        "create_task",
        column_id=columns["To do"],
        title="Draft the launch email",
        event_id="t-1",
        as_agent=agent_id,
    )["task"]
    coder.call("assign_task", task_id=task["id"], agent_id=agent_id, as_agent=agent_id)
    coder.call(
        "set_agent_status",
        task_id=task["id"],
        status="working",
        message="Drafting",
        as_agent=agent_id,
    )

    # It needs a human before sending anything.
    asked = coder.call(
        "request_approval",
        task_id=task["id"],
        question="Send the launch email to the list?",
        action_label="Send it",
        event_id="ask-1",
        as_agent=agent_id,
    )["approval_request"]
    assert asked["state"] == "open"
    assert endpoint.received == []

    # The person sees it waiting and approves it in the UI.
    assert ana.waiting_questions() == ["Send the launch email to the list?"]
    ana.approve(asked["id"], note="Go ahead")
    ana.approve(asked["id"], note="Go ahead")  # a double click
    assert ana.waiting_questions() == []

    # The approval wakes the agent: one signed webhook it can verify, even
    # after the double click.
    assert len(endpoint.received) == 1
    headers, body = endpoint.received[0]
    dispatch = json.loads(body)
    assert headers["X-Symban-Event"] == "approval.answered"
    assert _signature_is_valid(secret, headers, body)
    assert dispatch["task"]["id"] == task["id"]
    assert dispatch["activity"]["kind"] == "approved"
    assert dispatch["activity"]["actor"] == {
        "kind": "person",
        "id": ana.user.pk,
        "name": "Ana Lima",
    }
    assert dispatch["mcp"] == {
        "tool": "get_approval_request",
        "arguments": {"request_id": asked["id"]},
    }

    # The agent follows the hint, comments and moves the card to Done.
    hint = dispatch["mcp"]
    answered = coder.call(hint["tool"], **hint["arguments"])
    assert answered["approval_request"]["state"] == "approved"
    assert answered["approval_request"]["answer"] == "Go ahead"
    assert answered["approval_request"]["answered_by"] == {
        "kind": "person",
        "id": ana.user.pk,
        "name": "Ana Lima",
    }
    for _ in range(2):  # the agent retries a call whose response it lost
        coder.call(
            "add_comment",
            task_id=task["id"],
            text="Sent to 1,200 people.",
            event_id="c-1",
            as_agent=agent_id,
        )
    coder.call(
        "move_tasks",
        task_ids=[task["id"]],
        column_id=columns["Done"],
        event_id="m-1",
        as_agent=agent_id,
    )

    # The end state, as the agent reads it back: one comment, one webhook.
    done = coder.call("get_task", task_id=task["id"])["task"]
    assert done["column"] == {"id": columns["Done"], "name": "Done"}
    assert [(a["kind"], a["id"], a["status"]) for a in done["assignees"]] == [
        ("agent", agent_id, "working")
    ]
    assert [(e["kind"], e["actor"]["kind"]) for e in done["activity"]] == [
        ("created", "agent"),
        ("assigned", "agent"),
        ("status_changed", "agent"),
        ("approval_requested", "agent"),
        ("approved", "person"),
        ("comment", "agent"),
        ("moved", "agent"),
    ]
    assert [(d["agent"]["id"], d["event"], d["status"]) for d in done["deliveries"]] == [
        (agent_id, "approval.answered", "delivered")
    ]
    assert len(endpoint.received) == 1
