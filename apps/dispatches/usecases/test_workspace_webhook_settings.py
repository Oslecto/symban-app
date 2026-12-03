"""The workspace webhook settings a person manages on the agents page
(K31.6): save, turn on/off, rotate the secret, send a test and read them
back. UI-only (ADR-001, Exceptions): every write needs a person."""

import json
from collections.abc import Callable

import pytest
from django_q.models import OrmQ
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import (
    CredentialsNeedAPerson,
    InvalidWebhookAuthorization,
    InvalidWebhookUrl,
    WebhookHostNotAllowed,
)
from apps.agents.factories import AgentFactory
from apps.agents.models import Agent
from apps.agents.usecases import archive_agent
from apps.dispatches._dispatch_helpers import FakeWebhook
from apps.dispatches.domain.exceptions import InvalidManagerAgent, NoWorkspaceWebhook
from apps.dispatches.domain.health import WebhookHealth
from apps.dispatches.domain.outcomes import HttpResponse
from apps.dispatches.domain.signing import verify_signature
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.dispatches.gateways import workspace_webhook_gateway
from apps.dispatches.models import WebhookDelivery, WorkspaceWebhook
from apps.dispatches.usecases import (
    deliver_dispatch,
    get_workspace_webhook,
    rotate_workspace_webhook_secret,
    send_workspace_webhook_test,
    set_workspace_webhook,
    set_workspace_webhook_enabled,
)
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskFactory
from apps.tasks.models import TaskAssignee
from apps.tasks.usecases import assign_task
from apps.workspaces.factories import a_person

URL = "https://manager.example/route"
AUTHORIZATION = "Bearer ws-mgr-" + "z" * 30  # pragma: allowlist secret


def _row(workspace_id: int) -> WorkspaceWebhook:
    return WorkspaceWebhook.objects.get(workspace_id=workspace_id)


@pytest.fixture
def manager(db: None) -> Agent:
    return AgentFactory.create(name="Manager")


@pytest.mark.integration
@pytest.mark.django_db
class TestSave:
    def test_a_first_save_creates_it_off_and_returns_its_secret_once(self, manager: Agent) -> None:
        secret = set_workspace_webhook.execute(
            manager.workspace_id, manager.pk, f"  {URL} ", AUTHORIZATION, actor=a_person()
        )

        row = _row(manager.workspace_id)
        assert secret is not None and secret.startswith("whsec_") and row.secret == secret
        assert (row.manager_agent_id, row.url, row.authorization, row.enabled) == (
            manager.pk,
            URL,
            AUTHORIZATION,
            False,
        )

    def test_a_later_save_keeps_the_secret_and_the_on_off_state(self, manager: Agent) -> None:
        subscription = WorkspaceWebhookFactory.create(
            workspace=manager.workspace, manager_agent=manager, enabled=True
        )
        other = AgentFactory.create(workspace=manager.workspace)

        secret = set_workspace_webhook.execute(
            manager.workspace_id, other.pk, URL + "/v2", None, actor=a_person()
        )

        row = _row(manager.workspace_id)
        assert secret is None
        assert (row.secret, row.enabled) == (subscription.secret, True)
        assert (row.manager_agent_id, row.url) == (other.pk, URL + "/v2")

    def test_authorization_is_write_only_none_keeps_blank_clears_new_replaces(
        self, manager: Agent
    ) -> None:
        ws = manager.workspace_id
        set_workspace_webhook.execute(ws, manager.pk, URL, AUTHORIZATION, actor=a_person())

        set_workspace_webhook.execute(ws, manager.pk, URL, None, actor=a_person())
        kept = _row(ws).authorization
        set_workspace_webhook.execute(ws, manager.pk, URL, "  Bearer new  ", actor=a_person())
        replaced = _row(ws).authorization
        set_workspace_webhook.execute(ws, manager.pk, URL, "", actor=a_person())

        assert (kept, replaced, _row(ws).authorization) == (AUTHORIZATION, "Bearer new", "")

    def test_a_new_url_forgets_the_old_endpoints_health(self, manager: Agent) -> None:
        subscription = WorkspaceWebhookFactory.create(
            workspace=manager.workspace, manager_agent=manager, url=URL
        )
        workspace_webhook_gateway.record_failure(subscription.pk, 500, "HTTP 500")
        ws = manager.workspace_id

        set_workspace_webhook.execute(ws, manager.pk, URL, None, actor=a_person())
        same_url = _row(ws).health
        set_workspace_webhook.execute(ws, manager.pk, URL + "/new", None, actor=a_person())

        assert (same_url, _row(ws).health, _row(ws).last_error) == ("failing", "unknown", "")

    def test_replay_leaves_the_same_state_and_issues_no_second_secret(self, manager: Agent) -> None:
        ws = manager.workspace_id
        first = set_workspace_webhook.execute(ws, manager.pk, URL, AUTHORIZATION, actor=a_person())
        before = _row(ws)

        again = set_workspace_webhook.execute(ws, manager.pk, URL, AUTHORIZATION, actor=a_person())

        after = _row(ws)
        assert first is not None and again is None
        assert WorkspaceWebhook.objects.count() == 1
        assert (after.secret, after.url, after.authorization, after.enabled) == (
            before.secret,
            before.url,
            before.authorization,
            before.enabled,
        )

    def test_an_archived_agent_cannot_be_the_manager(self, manager: Agent) -> None:
        # K109: archive_agent refuses to archive the manager; this is the
        # other half, so a manager is never archived.
        archive_agent.execute(manager.workspace_id, manager.pk, actor=a_person())

        with pytest.raises(InvalidManagerAgent, match=r"^Choose an active agent"):
            set_workspace_webhook.execute(
                manager.workspace_id, manager.pk, URL, None, actor=a_person()
            )

        assert not WorkspaceWebhook.objects.exists()

    @pytest.mark.parametrize("manager_id", [None, 0, "other-workspace"])
    def test_the_manager_must_be_an_agent_of_the_workspace(
        self, manager: Agent, manager_id: int | str | None
    ) -> None:
        if manager_id == "other-workspace":
            manager_id = AgentFactory.create().pk
        assert not isinstance(manager_id, str)

        with pytest.raises(InvalidManagerAgent):
            set_workspace_webhook.execute(
                manager.workspace_id, manager_id, URL, None, actor=a_person()
            )

        assert not WorkspaceWebhook.objects.exists()

    @pytest.mark.parametrize(
        ("url", "error"),
        [
            ("http://manager.example/route", InvalidWebhookUrl),
            ("", InvalidWebhookUrl),
            ("https://127.0.0.1/hook", WebhookHostNotAllowed),
            ("https://user:pw@manager.example/", InvalidWebhookUrl),  # pragma: allowlist secret
            ("https://[", InvalidWebhookUrl),
            ("https://manager.example/" + "a" * 500, InvalidWebhookUrl),
        ],
    )
    def test_refuses_a_url_that_is_not_public_https(
        self, manager: Agent, url: str, error: type[Exception]
    ) -> None:
        with pytest.raises(error):
            set_workspace_webhook.execute(
                manager.workspace_id, manager.pk, url, None, actor=a_person()
            )

        assert not WorkspaceWebhook.objects.exists()

    def test_refuses_a_host_that_resolves_to_a_private_address(
        self, manager: Agent, dns: dict[str, list[str]]
    ) -> None:
        dns["manager.example"] = ["10.0.0.5"]

        with pytest.raises(WebhookHostNotAllowed):
            set_workspace_webhook.execute(
                manager.workspace_id, manager.pk, URL, None, actor=a_person()
            )

    @pytest.mark.parametrize("value", ["Bearer a\nX-Evil: 1", "Bearer \x00", "B" * 1001])
    def test_refuses_an_invalid_authorization_and_keeps_the_saved_one(
        self, manager: Agent, value: str
    ) -> None:
        ws = manager.workspace_id
        set_workspace_webhook.execute(ws, manager.pk, URL, AUTHORIZATION, actor=a_person())

        with pytest.raises(InvalidWebhookAuthorization):
            set_workspace_webhook.execute(ws, manager.pk, URL, value, actor=a_person())

        assert _row(ws).authorization == AUTHORIZATION

    def test_an_agent_cannot_change_it(self, manager: Agent) -> None:
        with pytest.raises(CredentialsNeedAPerson):
            set_workspace_webhook.execute(
                manager.workspace_id, manager.pk, URL, None, actor=Actor.agent(manager.pk)
            )

        assert not WorkspaceWebhook.objects.exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestEnabled:
    def test_turns_it_on_and_off_without_touching_the_agents_webhooks(self, manager: Agent) -> None:
        WorkspaceWebhookFactory.create(workspace=manager.workspace, manager_agent=manager)
        worker = AgentFactory.create(
            workspace=manager.workspace, webhook_url="https://worker.example/h"
        )
        ws = manager.workspace_id

        set_workspace_webhook_enabled.execute(ws, True, actor=a_person())
        on = _row(ws).enabled
        set_workspace_webhook_enabled.execute(ws, False, actor=a_person())

        assert (on, _row(ws).enabled) == (True, False)
        assert Agent.objects.get(pk=worker.pk).webhook_url == "https://worker.example/h"

    def test_replay_leaves_it_in_the_same_state(self, manager: Agent) -> None:
        WorkspaceWebhookFactory.create(workspace=manager.workspace, manager_agent=manager)

        set_workspace_webhook_enabled.execute(manager.workspace_id, True, actor=a_person())
        set_workspace_webhook_enabled.execute(manager.workspace_id, True, actor=a_person())

        assert _row(manager.workspace_id).enabled is True

    def test_without_a_webhook_says_so(self, manager: Agent) -> None:
        with pytest.raises(NoWorkspaceWebhook):
            set_workspace_webhook_enabled.execute(manager.workspace_id, True, actor=a_person())

    def test_an_agent_cannot_turn_it_on(self, manager: Agent) -> None:
        WorkspaceWebhookFactory.create(workspace=manager.workspace, manager_agent=manager)

        with pytest.raises(CredentialsNeedAPerson):
            set_workspace_webhook_enabled.execute(
                manager.workspace_id, True, actor=Actor.agent(manager.pk)
            )

        assert _row(manager.workspace_id).enabled is False


@pytest.mark.integration
@pytest.mark.django_db
class TestRotateSecret:
    def test_returns_a_new_secret_and_keeps_everything_else(self, manager: Agent) -> None:
        old = WorkspaceWebhookFactory.create(
            workspace=manager.workspace, manager_agent=manager, enabled=True
        )

        secret = rotate_workspace_webhook_secret.execute(manager.workspace_id, actor=a_person())

        row = _row(manager.workspace_id)
        assert secret.startswith("whsec_") and secret != old.secret
        assert (row.secret, row.url, row.enabled) == (secret, old.url, True)

    def test_each_rotation_replaces_the_previous_secret(self, manager: Agent) -> None:
        WorkspaceWebhookFactory.create(workspace=manager.workspace, manager_agent=manager)

        first = rotate_workspace_webhook_secret.execute(manager.workspace_id, actor=a_person())
        second = rotate_workspace_webhook_secret.execute(manager.workspace_id, actor=a_person())

        assert first != second and _row(manager.workspace_id).secret == second

    def test_without_a_webhook_says_so(self, manager: Agent) -> None:
        with pytest.raises(NoWorkspaceWebhook):
            rotate_workspace_webhook_secret.execute(manager.workspace_id, actor=a_person())

    def test_an_agent_cannot_rotate_it(self, manager: Agent) -> None:
        old = WorkspaceWebhookFactory.create(workspace=manager.workspace, manager_agent=manager)

        with pytest.raises(CredentialsNeedAPerson):
            rotate_workspace_webhook_secret.execute(
                manager.workspace_id, actor=Actor.agent(manager.pk)
            )

        assert _row(manager.workspace_id).secret == old.secret


@pytest.mark.integration
@pytest.mark.django_db
class TestSendTest:
    def test_queues_a_signed_version_2_test_to_the_workspace_webhook_even_when_off(
        self,
        manager: Agent,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        fake_webhook: Callable[..., FakeWebhook],
    ) -> None:
        subscription = WorkspaceWebhookFactory.create(
            workspace=manager.workspace, manager_agent=manager, authorization=AUTHORIZATION
        )
        fake = fake_webhook(HttpResponse(204))

        with django_capture_on_commit_callbacks(execute=True):
            dispatch_id = send_workspace_webhook_test.execute(
                manager.workspace_id, actor=a_person()
            )
        assert OrmQ.objects.count() == 1
        deliver_dispatch.execute(dispatch_id)

        row = WebhookDelivery.objects.get(dispatch_id=dispatch_id)
        assert (row.subscription_id, row.agent_id, row.task_id, row.event) == (
            subscription.pk,
            manager.pk,
            None,
            "test",
        )
        assert row.payload["version"] == 2 and row.payload["event"] == "test"
        assert row.payload["recipient"] == {"id": manager.pk, "name": "Manager"}
        [(url, body, headers)] = fake.calls
        assert url == subscription.url and headers["Authorization"] == AUTHORIZATION
        assert json.loads(body) == row.payload
        timestamp = headers["X-Symban-Timestamp"]
        assert verify_signature(
            subscription.secret, headers["X-Symban-Signature"], timestamp, body, now=int(timestamp)
        )
        assert subscription.secret not in body.decode()
        assert AUTHORIZATION not in body.decode()
        health = _row(manager.workspace_id)
        assert (health.health, health.last_status_code) == ("healthy", 204)

    def test_a_failed_test_only_marks_the_webhooks_health(
        self,
        manager: Agent,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        fake_webhook: Callable[..., FakeWebhook],
    ) -> None:
        task = TaskFactory.create(column__board=manager.board)  # its own board (K57.3)
        assign_task.execute(
            manager.workspace_id, task.pk, Actor.agent(manager.pk), actor=a_person()
        )
        WorkspaceWebhookFactory.create(workspace=manager.workspace, manager_agent=manager)
        fake_webhook(HttpResponse(403))

        dispatch_id = send_workspace_webhook_test.execute(manager.workspace_id, actor=a_person())
        deliver_dispatch.execute(dispatch_id)

        health = _row(manager.workspace_id)
        assert (health.health, health.last_status_code) == ("failing", 403)
        [assignee] = TaskAssignee.objects.filter(task_id=task.pk)
        assert assignee.agent_status == AgentStatus.NONE.value

    def test_each_click_is_a_new_test(self, manager: Agent) -> None:
        # Like an agent's Send test: a person asking again means a new test.
        WorkspaceWebhookFactory.create(workspace=manager.workspace, manager_agent=manager)

        first = send_workspace_webhook_test.execute(manager.workspace_id, actor=a_person())
        second = send_workspace_webhook_test.execute(manager.workspace_id, actor=a_person())

        assert first != second
        rows = WebhookDelivery.objects.filter(event="test")
        assert len({row.event_id for row in rows}) == 2

    def test_never_reaches_an_agents_own_webhook(self, manager: Agent) -> None:
        manager.webhook_url = "https://agent.example/h"
        manager.save()
        WorkspaceWebhookFactory.create(workspace=manager.workspace, manager_agent=manager)

        send_workspace_webhook_test.execute(manager.workspace_id, actor=a_person())

        [row] = WebhookDelivery.objects.all()
        assert row.subscription_id is not None

    def test_without_a_webhook_says_so_and_queues_nothing(self, manager: Agent) -> None:
        with pytest.raises(NoWorkspaceWebhook):
            send_workspace_webhook_test.execute(manager.workspace_id, actor=a_person())

        assert not WebhookDelivery.objects.exists()

    def test_an_agent_cannot_send_it(self, manager: Agent) -> None:
        WorkspaceWebhookFactory.create(workspace=manager.workspace, manager_agent=manager)

        with pytest.raises(CredentialsNeedAPerson):
            send_workspace_webhook_test.execute(manager.workspace_id, actor=Actor.agent(manager.pk))

        assert not WebhookDelivery.objects.exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestGet:
    def test_none_without_a_webhook(self, manager: Agent) -> None:
        assert get_workspace_webhook.execute(manager.workspace_id) is None

    def test_shows_settings_and_health_but_never_the_credentials(self, manager: Agent) -> None:
        subscription = WorkspaceWebhookFactory.create(
            workspace=manager.workspace, manager_agent=manager, authorization=AUTHORIZATION
        )
        workspace_webhook_gateway.record_failure(subscription.pk, 502, "HTTP 502")

        settings = get_workspace_webhook.execute(manager.workspace_id)

        assert settings is not None
        assert (settings.manager_agent_id, settings.manager_name, settings.url) == (
            manager.pk,
            "Manager",
            subscription.url,
        )
        assert settings.secret_prefix == subscription.secret[:12]
        assert (settings.has_authorization, settings.enabled) == (True, False)
        assert (settings.health, settings.last_status_code, settings.last_error) == (
            WebhookHealth.FAILING,
            502,
            "HTTP 502",
        )
        assert settings.last_failure_at is not None and settings.last_success_at is None
        assert subscription.secret not in repr(settings)
        assert AUTHORIZATION not in repr(settings)

    def test_only_its_own_workspaces_webhook(self, manager: Agent) -> None:
        WorkspaceWebhookFactory.create()

        assert get_workspace_webhook.execute(manager.workspace_id) is None
