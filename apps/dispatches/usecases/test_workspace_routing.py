"""Routing through an opt-in workspace webhook (K31.5.1), through the use
cases the UI and the MCP tools share: assign_task, move_task and
answer_approval. Off (or absent), each woken agent gets its own direct
delivery (payload version 1); on, the workspace's manager gets one
delivery per event (version 2) and no agent gets a direct one."""

import json

import pytest
from django.db import transaction
from django_q.models import OrmQ
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.domain.actors import Actor, ActorKind
from apps.agents.factories import AgentFactory
from apps.agents.models import Agent
from apps.boards.factories import ColumnFactory
from apps.boards.usecases import set_column_trigger
from apps.dispatches._dispatch_helpers import TEST_SECRET, agent_with_webhook
from apps.dispatches._routing_helpers import AUTHORIZATION, Workspace
from apps.dispatches.domain.events import DispatchEvent, event_id
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.dispatches.models import WebhookDelivery
from apps.dispatches.usecases import (
    last_deliveries,
    last_task_deliveries,
    list_deliveries,
    trigger_agents,
)
from apps.dispatches.usecases._routing import NAME_LOOKUPS
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.models import TaskAssignee
from apps.tasks.usecases import (
    answer_approval,
    list_activity,
    move_task,
    request_approval,
)


@pytest.fixture
def ws() -> Workspace:
    return Workspace()


@pytest.mark.integration
@pytest.mark.django_db
class TestRouting:
    def test_off_wakes_each_agent_directly_with_payload_version_1(self, ws: Workspace) -> None:
        ws.assign(ws.worker.id)

        [row] = ws.rows()
        assert ws.routed() == [("task.assigned", None, ws.worker.id)]
        assert row.event_id == ""
        assert "version" not in row.payload
        assert row.payload["agent"] == {"id": ws.worker.id, "name": ws.worker.name}

    def test_on_sends_one_delivery_to_the_manager_and_none_to_the_agent(
        self, ws: Workspace
    ) -> None:
        ws.turn(on=True)

        ws.assign(ws.worker.id)

        assert ws.routed() == [("task.assigned", ws.subscription.pk, ws.manager.id)]

    def test_the_manager_payload_is_version_2_with_the_whole_event(self, ws: Workspace) -> None:
        ws.turn(on=True)

        ws.assign(ws.worker.id)

        [row] = ws.rows()
        [entry] = list_activity.execute(ws.id, ws.task.id)
        payload = row.payload
        assert payload["version"] == 2
        assert payload["event"] == "task.assigned"
        assert payload["event_id"] == event_id(DispatchEvent.TASK_ASSIGNED, entry.id)
        assert row.event_id == payload["event_id"]
        assert payload["dispatch_id"] == str(row.dispatch_id)
        assert payload["workspace"] == {"id": ws.id, "name": ws.subscription.workspace.name}
        assert payload["recipient"] == {"id": ws.manager.id, "name": "Manager"}
        assert payload["actor"] == {"kind": "person", "id": ws.person.id, "name": entry.author.name}
        assert payload["task"]["id"] == ws.task.id
        assert payload["board"]["id"] == ws.task.column.board_id
        assert payload["assignees"] == [
            {"kind": "agent", "id": ws.worker.id, "name": ws.worker.name, "status": "none"}
        ]
        assert payload["target_agents"] == [{"id": ws.worker.id, "name": ws.worker.name}]
        assert payload["activity"]["id"] == entry.id
        assert payload["mcp"] == {"tool": "get_task", "arguments": {"task_id": ws.task.id}}

    def test_the_manager_payload_holds_no_secret(self, ws: Workspace) -> None:
        ws.turn(on=True)

        ws.assign(ws.worker.id)

        [row] = ws.rows()
        body = json.dumps(row.payload)
        for secret in (ws.subscription.secret, AUTHORIZATION, TEST_SECRET, "whsec_"):
            assert secret not in body

    def test_disabling_returns_to_direct_deliveries_with_agent_settings_intact(
        self, ws: Workspace
    ) -> None:
        other = agent_with_webhook(ws.task)
        before = sorted(
            Agent.objects.filter(pk__in=[ws.worker.pk, other.pk]).values_list(
                "webhook_url", "webhook_secret", "webhook_authorization"
            )
        )
        ws.turn(on=True)
        ws.assign(ws.worker.id)
        ws.turn(on=False)

        ws.assign(other.id)

        assert ws.routed() == [
            ("task.assigned", ws.subscription.pk, ws.manager.id),
            ("task.assigned", None, other.id),
        ]
        after = Agent.objects.filter(pk__in=[ws.worker.pk, other.pk]).values_list(
            "webhook_url", "webhook_secret", "webhook_authorization"
        )
        assert sorted(after) == before

    def test_an_unknown_task_raises_and_queues_nothing(self, ws: Workspace) -> None:
        ws.assign(ws.worker.id)
        [entry] = list_activity.execute(ws.id, ws.task.id)

        with pytest.raises(TaskNotFound):
            trigger_agents.execute(
                ws.person, DispatchEvent.TASK_ASSIGNED, 0, [ws.worker.id], activity=entry
            )

        assert len(ws.rows()) == 1

    def test_another_workspaces_webhook_does_not_route_this_one(self, ws: Workspace) -> None:
        WorkspaceWebhookFactory.create(enabled=True)

        ws.assign(ws.worker.id)

        assert ws.routed() == [("task.assigned", None, ws.worker.id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentDeliveryViews:
    """A workspace delivery is the webhook's, not the manager agent's own:
    the agents page, the task's Webhook section and the MCP delivery tools
    show only direct deliveries, so a failing workspace webhook never looks
    like a failing manager agent."""

    def test_a_workspace_delivery_is_not_listed_as_the_managers(self, ws: Workspace) -> None:
        ws.assign(ws.manager.id, actor=Actor.agent(ws.manager.id))
        ws.turn(on=True)
        ws.assign(ws.worker.id)
        assert ws.routed() == [("task.assigned", ws.subscription.pk, ws.manager.id)]

        assert list_deliveries.execute(ws.manager.id) == []
        assert ws.manager.id not in last_deliveries.execute(ws.id)
        assert last_task_deliveries.execute(ws.id, ws.task.id) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestNoEcho:
    def test_the_acting_agent_is_not_a_target(self, ws: Workspace) -> None:
        ws.turn(on=True)
        coder = agent_with_webhook(ws.task)

        ws.assign(ws.worker.id, actor=Actor.agent(coder.id))

        [row] = ws.rows()
        assert row.payload["target_agents"] == [{"id": ws.worker.id, "name": ws.worker.name}]
        assert row.payload["actor"]["id"] == coder.id

    def test_an_agent_assigning_itself_still_tells_the_manager_with_no_target(
        self, ws: Workspace
    ) -> None:
        ws.turn(on=True)

        ws.assign(ws.worker.id, actor=Actor.agent(ws.worker.id))

        [row] = ws.rows()
        assert (row.agent_id, row.payload["target_agents"]) == (ws.manager.id, [])

    def test_the_managers_own_action_is_not_echoed_back_to_it(self, ws: Workspace) -> None:
        ws.turn(on=True)

        ws.assign(ws.worker.id, actor=Actor.agent(ws.manager.id))

        assert ws.rows() == []


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentWithoutWebhook:
    @pytest.mark.parametrize("on", [False, True])
    def test_assigning_it_never_puts_it_in_error(self, ws: Workspace, on: bool) -> None:
        ws.turn(on=on)
        bare = AgentFactory.create(workspace_id=ws.id)

        ws.assign(bare.id)

        status = TaskAssignee.objects.get(task=ws.task, agent=bare).agent_status
        assert status == "none"
        expected = [("task.assigned", ws.subscription.pk, ws.manager.id)] if on else []
        assert ws.routed() == expected


@pytest.mark.integration
@pytest.mark.django_db
class TestOtherEvents:
    def test_entering_a_trigger_column_tells_the_manager_about_every_assignee(
        self, ws: Workspace
    ) -> None:
        reviewer = AgentFactory.create(workspace_id=ws.id)
        for agent_id in (ws.worker.id, reviewer.id):
            ws.assign(agent_id, actor=Actor.agent(agent_id))
        board = ws.task.column.board
        ready = ColumnFactory.create(board=board, name="Ready")
        set_column_trigger.execute(ws.id, ready.id, is_trigger=True)
        ws.turn(on=True)

        move_task.execute(ws.id, ws.task.id, ready.id, None, actor=Actor.agent(reviewer.id))

        [row] = ws.rows()
        assert (row.event, row.agent_id) == ("task.entered_trigger_column", ws.manager.id)
        assert [a["id"] for a in row.payload["assignees"]] == [ws.worker.id, reviewer.id]
        assert row.payload["target_agents"] == [{"id": ws.worker.id, "name": ws.worker.name}]
        assert row.payload["task"]["column"] == {"id": ready.id, "name": "Ready"}

    def test_an_answered_approval_points_the_manager_at_the_request(self, ws: Workspace) -> None:
        request = request_approval.execute(
            Actor.agent(ws.worker.id), ws.id, ws.task.id, "Ship it?", None, "e1"
        )
        ws.turn(on=True)

        answer_approval.execute(ws.person, ws.id, request.pk, True, "Go")

        [row] = ws.rows()
        assert (row.event, row.agent_id) == ("approval.answered", ws.manager.id)
        assert row.payload["target_agents"] == [{"id": ws.worker.id, "name": ws.worker.name}]
        assert row.payload["mcp"] == {
            "tool": "get_approval_request",
            "arguments": {"request_id": request.pk},
        }
        assert row.payload["activity"]["text"] == "Go"


@pytest.mark.integration
@pytest.mark.django_db
class TestIdempotency:
    def test_replay_of_the_same_event_queues_one_delivery_and_one_job(
        self, ws: Workspace, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        ws.turn(on=True)
        ws.assign(ws.worker.id)
        [entry] = list_activity.execute(ws.id, ws.task.id)
        WebhookDelivery.objects.all().delete()

        with django_capture_on_commit_callbacks(execute=True):
            for _ in range(2):
                trigger_agents.execute(
                    ws.person,
                    DispatchEvent.TASK_ASSIGNED,
                    ws.task.id,
                    [ws.worker.id],
                    activity=entry,
                )

        assert len(ws.rows()) == 1
        assert OrmQ.objects.count() == 1

    def test_the_delivery_is_queued_only_after_commit(
        self, ws: Workspace, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        ws.turn(on=True)

        with django_capture_on_commit_callbacks(execute=True):
            ws.assign(ws.worker.id)
            assert OrmQ.objects.count() == 0

        # The live board signal (K38.5) is another on-commit callback; the
        # delivery is the one queued job.
        assert OrmQ.objects.count() == 1

    def test_a_rollback_leaves_no_delivery(self, ws: Workspace) -> None:
        ws.turn(on=True)

        with pytest.raises(RuntimeError), transaction.atomic():
            ws.assign(ws.worker.id)
            raise RuntimeError("the triggering use case failed after the trigger")

        assert ws.rows() == []


@pytest.mark.unit
def test_every_actor_kind_has_its_own_name_lookup() -> None:
    # K134.2 review: a new kind must be named from its own table, never
    # fall through to another kind's.
    assert set(NAME_LOOKUPS) == set(ActorKind)
