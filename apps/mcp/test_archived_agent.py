"""K109 over HTTP, with real tokens: an archived agent's token stops
working until it is restored, it cannot be named in as_agent, and it
cannot be assigned."""

import json
from typing import Any

import pytest
from django.test import Client

from apps.agents._archive_helpers import World
from apps.agents.usecases import (
    archive_agent,
    generate_agent_token,
    issue_workspace_token,
    unarchive_agent,
)
from apps.tasks.usecases import list_activity

JSONObject = dict[str, Any]
PING = {"jsonrpc": "2.0", "id": 1, "method": "ping"}


def _post(client: Client, token: str, message: JSONObject) -> Any:
    return client.post(
        "/mcp",
        data=json.dumps(message),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )


def _call(client: Client, token: str, tool: str, arguments: JSONObject) -> JSONObject:
    params = {"name": tool, "arguments": arguments}
    response = _post(
        client, token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    )
    assert response.status_code == 200, response.content
    result: JSONObject = response.json()["result"]
    return result


@pytest.fixture
def world(db: None) -> World:
    return World()


def _archived_message(agent_id: int) -> str:
    return (
        f"Agent {agent_id} is archived: it cannot act, be assigned or be edited. "
        "Restore it first (unarchive_agent, or Restore on the agents page)."
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedAgentOverHttp:
    def test_its_token_answers_401_until_it_is_restored(self, client: Client, world: World) -> None:
        token = generate_agent_token.execute(world.workspace_id, world.coder.pk)
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        archived = _post(client, token, PING)
        unarchive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
        restored = _post(client, token, PING)

        assert (archived.status_code, archived.json()) == (
            401,
            {"error": "Invalid or revoked token."},
        )
        assert restored.status_code == 200

    def test_it_cannot_be_named_in_as_agent(self, client: Client, world: World) -> None:
        token = issue_workspace_token.execute(world.workspace_id, "Claude", world.person).raw
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
        before = len(list_activity.execute(world.workspace_id, world.ceo_task.pk))

        result = _call(
            client,
            token,
            "add_comment",
            {
                "task_id": world.ceo_task.pk,
                "text": "hi",
                "event_id": "c1",
                "as_agent": world.coder.pk,
            },
        )

        assert result == {
            "content": [{"type": "text", "text": _archived_message(world.coder.pk)}],
            "isError": True,
        }
        assert len(list_activity.execute(world.workspace_id, world.ceo_task.pk)) == before

    def test_it_cannot_be_assigned(self, client: Client, world: World) -> None:
        token = issue_workspace_token.execute(world.workspace_id, "Claude", world.person).raw
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        result = _call(
            client,
            token,
            "assign_task",
            {"task_id": world.ceo_task.pk, "agent_id": world.coder.pk, "as_agent": world.ceo.pk},
        )

        assert result["isError"] is True
        assert result["content"][0]["text"] == _archived_message(world.coder.pk)

    def test_list_agents_and_get_task_show_it_archived(self, client: Client, world: World) -> None:
        token = issue_workspace_token.execute(world.workspace_id, "Claude", world.person).raw
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        listed = _call(client, token, "list_agents", {})["structuredContent"]["agents"]
        task = _call(client, token, "get_task", {"task_id": world.done_task.pk})
        assignees = task["structuredContent"]["task"]["assignees"]

        assert world.coder.pk not in [a["id"] for a in listed]
        assert [(a["id"], a["archived"]) for a in assignees] == [(world.coder.pk, True)]
