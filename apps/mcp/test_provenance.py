"""K31.1: task activities written through MCP record which credential was
used (source, kind, row id) and never the credential itself."""

import json
import logging

import pytest
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.domain.tokens import hash_token
from apps.agents.factories import AgentFactory
from apps.agents.usecases import authenticate_token, generate_agent_token, issue_workspace_token
from apps.boards._column_helpers import new_board
from apps.tasks._activity_helpers import timeline
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_comment, create_task
from apps.workspaces.factories import a_person


def _comment_over_mcp(client: Client, token: str, task_id: int, as_agent: int) -> None:
    params = {
        "name": "add_comment",
        "arguments": {
            "task_id": task_id,
            "text": "On it",
            "event_id": "evt-1",
            "as_agent": as_agent,
        },
    }
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    response = client.post(
        "/mcp",
        data=json.dumps(call),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.json()["result"]["isError"] is False


@pytest.mark.integration
@pytest.mark.django_db
class TestCredentialProvenance:
    def test_an_agent_token_entry_names_the_token_and_not_its_secret(
        self, client: Client, caplog: pytest.LogCaptureFixture
    ) -> None:
        workspace_id, _, (todo, _, _) = new_board()
        task = create_task.execute(workspace_id, todo, TaskData(title="A"), actor=a_person())
        agent = AgentFactory.create(workspace_id=workspace_id)
        raw = generate_agent_token.execute(workspace_id, agent.id)
        token_id = authenticate_token.execute(raw).credential_id

        with caplog.at_level(logging.DEBUG):
            _comment_over_mcp(client, raw, task.id, agent.id)

        kind, _, text, payload = timeline(task.id)[-1]
        assert (kind, text) == ("comment", "On it")
        assert payload == {"source": "mcp", "credential": {"kind": "agent_token", "id": token_id}}
        stored = json.dumps([entry[3] for entry in timeline(task.id)])
        for secret in (raw, raw[4:], hash_token(raw), raw[:10]):
            assert secret not in stored
            assert secret not in caplog.text

    def test_a_workspace_token_entry_names_the_token_and_as_agent_as_actor(
        self, client: Client
    ) -> None:
        workspace_id, _, (todo, _, _) = new_board()
        task = create_task.execute(workspace_id, todo, TaskData(title="A"), actor=a_person())
        agent = AgentFactory.create(workspace_id=workspace_id)
        issued = issue_workspace_token.execute(workspace_id, "Claude", a_person())

        _comment_over_mcp(client, issued.raw, task.id, agent.id)

        kind, actor, _, payload = timeline(task.id)[-1]
        assert (kind, actor) == ("comment", Actor.agent(agent.id))
        assert payload == {
            "source": "mcp",
            "credential": {"kind": "workspace_token", "id": issued.id},
        }

    def test_a_replayed_call_adds_no_second_entry(self, client: Client) -> None:
        workspace_id, _, (todo, _, _) = new_board()
        task = create_task.execute(workspace_id, todo, TaskData(title="A"), actor=a_person())
        agent = AgentFactory.create(workspace_id=workspace_id)
        raw = generate_agent_token.execute(workspace_id, agent.id)

        _comment_over_mcp(client, raw, task.id, agent.id)
        _comment_over_mcp(client, raw, task.id, agent.id)

        assert [entry[0] for entry in timeline(task.id)] == ["created", "comment"]

    def test_a_persons_entry_has_no_credential(self) -> None:
        workspace_id, _, (todo, _, _) = new_board()
        person = a_person()

        task = create_task.execute(workspace_id, todo, TaskData(title="A"), actor=person)
        add_comment.execute(workspace_id, task.id, "Looks good", actor=person)

        assert all("credential" not in p and "source" not in p for *_, p in timeline(task.id))
