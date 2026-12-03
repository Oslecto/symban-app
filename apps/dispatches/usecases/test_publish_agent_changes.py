"""Agent and credential changes published to the workspace webhook
(K31.5.2): a new agent, its webhook settings, and the workspace's MCP
tokens. Credentials only ever show as indicators (set / not set): never
a URL, a secret, an Authorization value or a token."""

import json
from collections.abc import Callable
from typing import Any

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.entities import AgentColor, AgentData
from apps.agents.domain.events import agent_event, workspace_token_event
from apps.agents.factories import AgentFactory
from apps.agents.models import Agent
from apps.agents.usecases import (
    create_agent,
    issue_workspace_token,
    revoke_workspace_token,
    rotate_webhook_secret,
    rotate_workspace_token,
    set_agent_webhook,
    update_agent,
)
from apps.dispatches._routing_helpers import AUTHORIZATION, Workspace
from apps.dispatches.domain.events import DispatchEvent, SubjectKind, change_event_id
from apps.dispatches.models import WebhookDelivery

URL = "https://coder.example/hook?token=url-borne-credential"
BEARER = "Bearer agent-" + "z" * 32  # pragma: allowlist secret


@pytest.fixture
def ws() -> Workspace:
    workspace = Workspace()
    workspace.turn(on=True)
    return workspace


def _coder(ws: Workspace) -> int:
    return AgentFactory.create(workspace_id=ws.id, name="Coder").pk


def _payload(ws: Workspace) -> dict[str, Any]:
    [row] = ws.rows()
    payload: dict[str, Any] = row.payload
    return payload


def _create_agent(ws: Workspace, actor: Actor) -> None:
    create_agent.execute(ws.id, AgentData(name="Coder", color=AgentColor.GREEN), actor=actor)


def _update_agent(ws: Workspace, actor: Actor) -> None:
    update_agent.execute(ws.id, _coder(ws), name="Coder 2", color="pink", actor=actor)


def _set_webhook(ws: Workspace, actor: Actor) -> None:
    set_agent_webhook.execute(ws.id, _coder(ws), URL, BEARER, actor=actor)


def _rotate_secret(ws: Workspace, actor: Actor) -> None:
    agent_id = _coder(ws)
    set_agent_webhook.execute(ws.id, agent_id, URL, actor=Actor.agent(ws.manager.id))
    rotate_webhook_secret.execute(ws.id, agent_id, actor=actor)


def _issue_token(ws: Workspace, actor: Actor) -> None:
    issue_workspace_token.execute(ws.id, "Claude", actor)


def _rotate_token(ws: Workspace, actor: Actor) -> None:
    token = issue_workspace_token.execute(ws.id, "Claude", ws.person)
    WebhookDelivery.objects.all().delete()
    rotate_workspace_token.execute(ws.id, token.id, actor)


def _revoke_token(ws: Workspace, actor: Actor) -> None:
    token = issue_workspace_token.execute(ws.id, "Claude", ws.person)
    WebhookDelivery.objects.all().delete()
    revoke_workspace_token.execute(ws.id, token.id, actor)


Action = Callable[[Workspace, Actor], None]

# (action, event, subject kind)
CASES: list[tuple[Action, str, str]] = [
    (_create_agent, "agent.created", "agent"),
    (_update_agent, "agent.updated", "agent"),
    (_set_webhook, "agent.webhook_changed", "agent"),
    (_rotate_secret, "agent.webhook_secret_rotated", "agent"),
    (_issue_token, "workspace_token.issued", "workspace_token"),
    (_rotate_token, "workspace_token.rotated", "workspace_token"),
    (_revoke_token, "workspace_token.revoked", "workspace_token"),
]
IDS = [case[1] for case in CASES]
# Workspace tokens are a person's to manage (CredentialsNeedAPerson).
PERSON_ONLY = {"workspace_token.issued", "workspace_token.rotated", "workspace_token.revoked"}


@pytest.mark.integration
@pytest.mark.django_db
class TestOn:
    @pytest.mark.parametrize(("action", "event", "kind"), CASES, ids=IDS)
    def test_one_version_2_change_to_the_manager(
        self, ws: Workspace, action: Action, event: str, kind: str
    ) -> None:
        action(ws, ws.person)

        [row] = [r for r in ws.rows() if r.event == event]
        payload = row.payload
        assert (row.subscription_id, row.agent_id, row.task_id) == (
            ws.subscription.pk,
            ws.manager.id,
            None,
        )
        assert (payload["version"], payload["board"], payload["task"]) == (2, None, None)
        change = payload["change"]
        assert change["subject"]["kind"] == kind
        assert (payload["actor"]["kind"], payload["actor"]["id"]) == ("person", ws.person.id)
        assert row.event_id == change_event_id(
            DispatchEvent(event), SubjectKind(kind), change["subject"]["id"], change["revision"]
        )

    @pytest.mark.parametrize(("action", "event", "kind"), CASES, ids=IDS)
    def test_carries_no_credential(
        self, ws: Workspace, action: Action, event: str, kind: str
    ) -> None:
        action(ws, ws.person)

        bodies = [json.dumps(row.payload) for row in ws.rows()]
        stored = Agent.objects.values_list("webhook_secret", "webhook_authorization")
        secrets = {s for pair in stored for s in pair if s}
        for body in bodies:
            for secret in (*secrets, URL, "url-borne-credential", BEARER, AUTHORIZATION):
                assert secret not in body
            assert ws.subscription.secret not in body

    def test_a_new_agent_hints_list_agents(self, ws: Workspace) -> None:
        _create_agent(ws, ws.person)

        payload = _payload(ws)
        assert payload["change"]["subject"]["name"] == "Coder"
        assert payload["change"]["details"] == {"color": "green"}
        assert payload["change"]["revision"] == 0
        assert payload["mcp"] == {"tool": "list_agents", "arguments": {}}

    def test_webhook_settings_show_only_whether_each_is_set(self, ws: Workspace) -> None:
        agent_id = _coder(ws)

        set_agent_webhook.execute(ws.id, agent_id, URL, BEARER, actor=ws.person)
        set_agent_webhook.execute(ws.id, agent_id, URL, "", actor=ws.person)
        set_agent_webhook.execute(ws.id, agent_id, "", actor=ws.person)

        details = [row.payload["change"]["details"] for row in ws.rows()]
        assert details == [
            {
                "has_url": True,
                "url_changed": True,
                "has_authorization": True,
                "authorization_changed": True,
                "secret_issued": True,
            },
            {
                "has_url": True,
                "url_changed": False,
                "has_authorization": False,
                "authorization_changed": True,
                "secret_issued": False,
            },
            {
                "has_url": False,
                "url_changed": True,
                "has_authorization": False,
                "authorization_changed": False,
                "secret_issued": False,
            },
        ]
        assert [row.payload["change"]["revision"] for row in ws.rows()] == [1, 2, 3]

    def test_a_new_token_is_named_by_its_label_never_by_its_value(self, ws: Workspace) -> None:
        issued = issue_workspace_token.execute(ws.id, "Claude", ws.person)

        payload = _payload(ws)
        assert payload["change"]["subject"] == {
            "kind": "workspace_token",
            "id": issued.id,
            "name": "Claude",
        }
        assert payload["change"]["details"] == {}
        assert issued.raw not in json.dumps(payload)
        assert issued.raw[:8] not in json.dumps(payload)

    def test_a_rotated_token_names_the_one_it_replaced(self, ws: Workspace) -> None:
        old = issue_workspace_token.execute(ws.id, "Claude", ws.person)
        WebhookDelivery.objects.all().delete()

        new = rotate_workspace_token.execute(ws.id, old.id, ws.person)

        change = _payload(ws)["change"]
        assert change["subject"] == {"kind": "workspace_token", "id": new.id, "name": "Claude"}
        assert change["details"] == {"replaced_token_id": old.id}


@pytest.mark.integration
@pytest.mark.django_db
class TestNotSent:
    @pytest.mark.parametrize(("action", "event", "kind"), CASES, ids=IDS)
    def test_with_the_webhook_off(
        self, ws: Workspace, action: Action, event: str, kind: str
    ) -> None:
        ws.turn(on=False)

        action(ws, ws.person)

        assert ws.rows() == []

    @pytest.mark.parametrize(
        ("action", "event", "kind"),
        [case for case in CASES if case[1] not in PERSON_ONLY],
        ids=[i for i in IDS if i not in PERSON_ONLY],
    )
    def test_when_the_manager_did_it(
        self, ws: Workspace, action: Action, event: str, kind: str
    ) -> None:
        action(ws, Actor.agent(ws.manager.id))

        assert [r for r in ws.rows() if r.event == event] == []

    def test_when_the_webhook_settings_are_saved_unchanged(self, ws: Workspace) -> None:
        agent_id = _coder(ws)
        set_agent_webhook.execute(ws.id, agent_id, URL, BEARER, actor=ws.person)

        set_agent_webhook.execute(ws.id, agent_id, URL, actor=ws.person)
        set_agent_webhook.execute(ws.id, agent_id, URL, BEARER, actor=ws.person)

        assert len(ws.rows()) == 1

    def test_when_a_revoked_token_is_revoked_again(self, ws: Workspace) -> None:
        token = issue_workspace_token.execute(ws.id, "Claude", ws.person)
        revoke_workspace_token.execute(ws.id, token.id, ws.person)

        revoke_workspace_token.execute(ws.id, token.id, ws.person)

        assert [r.event for r in ws.rows()] == ["workspace_token.issued", "workspace_token.revoked"]

    def test_when_a_token_revoked_while_off_is_revoked_again_once_on(self, ws: Workspace) -> None:
        # The repeat changes nothing: publishing it would report an old
        # revocation as new.
        ws.turn(on=False)
        token = issue_workspace_token.execute(ws.id, "Claude", ws.person)
        revoke_workspace_token.execute(ws.id, token.id, ws.person)
        ws.turn(on=True)

        revoke_workspace_token.execute(ws.id, token.id, ws.person)

        assert ws.rows() == []


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentCreatedOverMcp:
    """The MCP create_agent tool passes its (as_agent, event_id) and names
    its as_agent as the actor (K31.4 + K31.5.2)."""

    def test_replay_publishes_once_naming_the_as_agent(self, ws: Workspace) -> None:
        caller = AgentFactory.create(workspace_id=ws.id, name="Caller")
        event = agent_event(caller.pk, "evt-1")
        data = AgentData(name="Coder", color=AgentColor.GREEN)

        first = create_agent.execute(ws.id, data, event, actor=Actor.agent(caller.pk))
        second = create_agent.execute(ws.id, data, event, actor=Actor.agent(caller.pk))

        assert second.pk == first.pk
        [row] = ws.rows()
        assert row.event == "agent.created"
        assert row.payload["change"]["subject"]["id"] == first.pk
        assert (row.payload["actor"]["kind"], row.payload["actor"]["id"]) == ("agent", caller.pk)

    def test_a_late_replay_publishes_no_second_creation(self, ws: Workspace) -> None:
        # The outbox dedupes a same-revision event_id; once the agent's
        # revision has moved on, only the use case can keep a replay quiet.
        caller = AgentFactory.create(workspace_id=ws.id, name="Caller")
        event = agent_event(caller.pk, "evt-1")
        data = AgentData(name="Coder", color=AgentColor.GREEN)
        agent = create_agent.execute(ws.id, data, event, actor=Actor.agent(caller.pk))
        set_agent_webhook.execute(ws.id, agent.pk, URL, actor=ws.person)

        create_agent.execute(ws.id, data, event, actor=Actor.agent(caller.pk))

        assert [r.event for r in ws.rows()] == ["agent.created", "agent.webhook_changed"]

    def test_the_manager_creating_over_mcp_is_not_sent_back(self, ws: Workspace) -> None:
        event = agent_event(ws.manager.id, "evt-1")
        data = AgentData(name="Coder", color=AgentColor.GREEN)

        create_agent.execute(ws.id, data, event, actor=Actor.agent(ws.manager.id))

        assert ws.rows() == []


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentCreatedByAWorkspaceTokenWithoutAsAgent:
    """K65: no agent acts, so the change has a null actor and names the
    workspace token; the replay is keyed by that token."""

    def test_replay_publishes_once_with_no_actor_and_the_credential(self, ws: Workspace) -> None:
        token = issue_workspace_token.execute(ws.id, "Claude", ws.person)
        auth = AuthContext.for_workspace_token(ws.id, token.id)
        event = workspace_token_event(token.id, "evt-1")
        data = AgentData(name="Coder", color=AgentColor.GREEN)

        first = create_agent.execute(ws.id, data, event, credential=auth)
        second = create_agent.execute(ws.id, data, event, credential=auth)

        assert second.pk == first.pk
        assert Agent.objects.filter(name="Coder").count() == 1
        [row] = [r for r in ws.rows() if r.event == "agent.created"]
        assert row.payload["actor"] is None
        assert row.payload["change"]["subject"]["id"] == first.pk
        assert row.payload["change"]["credential"] == {"kind": "workspace_token", "id": token.id}
