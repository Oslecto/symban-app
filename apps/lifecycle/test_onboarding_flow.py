"""K326.6, end to end through the public integration URL: Symban announces
its own onboarding as any outside system would (K326, option D). A real
generic JSON integration on an onboarding board, grouped by `{user_id}`,
reading `event`, with one "Move to column" rule per event, receives the
signed POSTs on a live server; each person's card walks Signed up ->
Agent connected -> First card.

The jobs run by hand, in the order a test picks: the emitter's sends
(lifecycle), then the integration's applies, as the worker would.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django_q.conf import Conf
from django_q.models import OrmQ

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.usecases import generate_agent_token
from apps.boards._column_helpers import new_board
from apps.integrations import worker as integrations_worker
from apps.integrations.domain.edits import IntegrationEdit
from apps.integrations.domain.rules import MoveTo
from apps.integrations.gateways import queue_gateway
from apps.integrations.models import IntegrationDelivery
from apps.integrations.usecases import (
    create_integration,
    generate_integration_secret,
    update_integration,
)
from apps.lifecycle import worker as lifecycle_worker
from apps.lifecycle.gateways import onboarding_event_gateway
from apps.lifecycle.models import OnboardingEvent
from apps.lifecycle.usecases import sweep_onboarding_events
from apps.tasks.models import Task
from apps.workspaces._invitations_helpers import an_invitation
from apps.workspaces._signup_helpers import PASSWORD, a_pending_signup, open_signup_settings
from apps.workspaces._signup_helpers import token_of as signup_token_of
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, UserFactory
from apps.workspaces.models import Membership, Workspace

ANA = "ana@example.com"
BRUNO = "bruno@example.com"
SIGNED_UP, AGENT_CONNECTED, FIRST_CARD = "Signed up", "Agent connected", "First card"


@dataclass
class Onboarding:
    """The operator's onboarding board and its integration, as the owner's ops
    steps set them up (K326 comment 14791)."""

    board_id: int
    columns: dict[int, str]
    integration_id: int


def _set_up(live_server: Any, settings: Any) -> Onboarding:
    """Any: pytest-django's live_server and settings."""
    staff = UserFactory.create()
    workspace_id, board_id, column_ids = new_board(name="Onboarding")
    MembershipFactory.create(workspace_id=workspace_id, user=staff, role=Role.OWNER)
    operator = Actor.person(staff.pk)
    signed_up, connected, first = column_ids
    integration = create_integration.execute(
        workspace_id, signed_up, "Symban", "generic_json", actor=operator
    )
    rules = {"signup": MoveTo(signed_up), "agent_connected": MoveTo(connected)}
    edit = IntegrationEdit(
        title_template="{email} — {workspace.name}",
        group_by_template="{user_id}",
        action_path="event",
        action_rules={**rules, "first_card": MoveTo(first)},
    )
    update_integration.execute(workspace_id, integration.pk, edit, actor=operator)
    secret = generate_integration_secret.execute(
        workspace_id, integration.pk, "hmac", actor=operator
    )
    settings.ONBOARDING_EVENTS_URL = f"{live_server.url}/hooks/{integration.public_id}/"
    settings.ONBOARDING_EVENTS_SECRET = secret
    settings.INTERNAL_USER_IDS = [staff.pk]
    names = dict(zip(column_ids, (SIGNED_UP, AGENT_CONNECTED, FIRST_CARD), strict=True))
    return Onboarding(board_id, names, integration.pk)


def _sign_up(email: str, invitation_id: int | None = None) -> User:
    """Through the pages: the emailed link, then name and password."""
    client = Client()
    client.get(f"/signup/{signup_token_of(a_pending_signup(email))}/")
    form = {"name": email.split("@")[0].title(), "password": PASSWORD}
    response = client.post("/signup/finish/", {**form, "invitation": invitation_id or ""})
    assert response.status_code == 302, response.content
    return User.objects.get(email=email)


def _queued(func: str) -> list[int]:
    """Take the queued jobs of `func` off the queue: their single argument,
    oldest first."""
    jobs = [job for job in OrmQ.objects.order_by("pk") if job.task["func"] == func]
    OrmQ.objects.filter(pk__in=[job.pk for job in jobs]).delete()
    return [job.task["args"][0] for job in jobs]


def _run_jobs(order: Callable[[list[int]], list[int]] = list) -> None:
    """The emitter's sends, in `order` (each POST reaches the live server,
    which queues its apply), then the integration's applies as they came."""
    for row_id in order(_queued(onboarding_event_gateway.SEND)):
        lifecycle_worker.send_onboarding_event(row_id)
    for delivery_id in _queued(queue_gateway.APPLY):
        integrations_worker.apply_delivery(delivery_id)


def _board(onboarding: Onboarding) -> dict[str, str]:
    """Each card's title and the name of its column."""
    tasks = Task.objects.filter(board_id=onboarding.board_id, archived_at__isnull=True)
    return {task.title: onboarding.columns[task.column_id] for task in tasks}


def _workspace_of(person: User) -> Workspace:
    return Membership.objects.select_related("workspace").get(user=person).workspace


def _title(person: User) -> str:
    return f"{person.email} — {_workspace_of(person).name}"


def _deliveries(onboarding: Onboarding) -> list[tuple[str, str, int]]:
    """(dedupe key, effect, replays) of each delivery, oldest first."""
    return list(
        IntegrationDelivery.objects.filter(integration_id=onboarding.integration_id)
        .order_by("pk")
        .values_list("key", "effect", "replays")
    )


def _mcp(token: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Any: a JSON-RPC answer."""
    response = Client().post(
        "/mcp",
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.content
    answer: dict[str, Any] = response.json()
    return answer


def _connect_agent_and_write(person: User) -> None:
    """An agent of `person`'s workspace makes its first call (ping), then
    its first write on a card, over MCP with its own token."""
    workspace_id = _workspace_of(person).pk
    _, board_id, columns = new_board(workspace_id, "Work")
    agent = AgentFactory.create(workspace_id=workspace_id, board_id=board_id)
    token = generate_agent_token.execute(workspace_id, agent.pk)
    _mcp(token, "ping", {})
    arguments = {"column_id": columns[0], "title": "Hi", "event_id": "e1", "as_agent": agent.pk}
    result = _mcp(token, "tools/call", {"name": "create_task", "arguments": arguments})["result"]
    assert result["isError"] is False, result["content"]


@pytest.fixture
def onboarding(live_server: Any, settings: Any, monkeypatch: pytest.MonkeyPatch) -> Onboarding:
    """Jobs land in the queue instead of running inline (dev's `sync`), so
    the test runs them, in its order."""
    monkeypatch.setattr(Conf, "SYNC", False)
    open_signup_settings(settings)
    settings.INVITATIONS_ENABLED = True
    return _set_up(live_server, settings)


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestOnboardingThroughThePublicUrl:
    def test_a_sign_up_walks_its_card_forward(self, onboarding: Onboarding) -> None:
        ana = _sign_up(ANA)
        _run_jobs()
        assert _board(onboarding) == {_title(ana): SIGNED_UP}

        _connect_agent_and_write(ana)
        _run_jobs()

        assert _board(onboarding) == {_title(ana): FIRST_CARD}
        assert _deliveries(onboarding) == [
            (f"onb-signup-{ana.pk}", "created", 0),
            (f"onb-agent_connected-{ana.pk}", "moved", 0),
            (f"onb-first_card-{ana.pk}", "moved", 0),
        ]

    def test_a_late_joiner_arriving_out_of_order_ends_in_the_right_column(
        self, onboarding: Onboarding
    ) -> None:
        ana = _sign_up(ANA)
        _connect_agent_and_write(ana)
        _run_jobs()
        invitation = an_invitation(_workspace_of(ana).pk, ana.pk, BRUNO)

        bruno = _sign_up(BRUNO, invitation.pk)
        _run_jobs(order=lambda row_ids: row_ids[::-1])

        assert _board(onboarding) == {_title(ana): FIRST_CARD, _title(bruno): FIRST_CARD}
        assert [key for key, *_ in _deliveries(onboarding)[3:]] == [
            f"onb-first_card-{bruno.pk}",
            f"onb-agent_connected-{bruno.pk}",
            f"onb-signup-{bruno.pk}",
        ]

    def test_idempotent_onboarding_flow_sent_again(self, onboarding: Onboarding) -> None:
        """Every event sent again, as a requeue and the sweep
        would: the integration answers each as a duplicate and nothing
        moves."""
        ana = _sign_up(ANA)
        _connect_agent_and_write(ana)
        _run_jobs()
        before = _board(onboarding)

        OnboardingEvent.objects.update(status="pending")
        sweep_onboarding_events.execute()
        _run_jobs()

        assert _board(onboarding) == before == {_title(ana): FIRST_CARD}
        assert [replays for *_, replays in _deliveries(onboarding)] == [1, 1, 1]
        assert set(OnboardingEvent.objects.values_list("status", flat=True)) == {"sent"}
