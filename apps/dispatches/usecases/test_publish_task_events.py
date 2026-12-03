"""Task business events published to the workspace webhook (K31.5.2),
through the use cases the UI and the MCP tools share. On: one delivery
(payload version 2) to the manager per committed change. Off: nothing, as
these events never woke agents. Never when the manager did it."""

import json
from collections.abc import Callable

import pytest
from django.db import transaction
from django_q.models import OrmQ
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.boards.factories import ColumnFactory
from apps.dispatches._dispatch_helpers import TEST_SECRET
from apps.dispatches._routing_helpers import AUTHORIZATION, Workspace
from apps.dispatches.domain.events import DispatchEvent, event_id
from apps.dispatches.models import WebhookDelivery
from apps.integrations.factories import IntegrationFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.add_comment import TOOL as ADD_COMMENT
from apps.tasks.domain.checklists import ChecklistItemChange
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.gateways import task_gateway
from apps.tasks.usecases import (
    add_comment,
    archive_task,
    assign_task,
    create_task,
    move_task,
    request_approval,
    set_agent_status,
    set_checklist_item,
    unarchive_task,
    unassign_task,
    update_task,
)
from apps.workspaces.factories import MembershipFactory

# Authored text as people and agents write it: Markdown, HTML-looking text,
# line breaks and non-ASCII. The payload carries it untouched.
RAW = "**Done** <b>not html</b>\n- naïve `code` & 'quotes'"


@pytest.fixture
def ws() -> Workspace:
    workspace = Workspace()
    # The worker is assigned (while off) so it can comment, set its status
    # and ask; that assignment queued its own direct delivery, cleared here.
    workspace.assign(workspace.worker.id)
    WebhookDelivery.objects.all().delete()
    return workspace


def _comment(ws: Workspace, actor: Actor) -> None:
    add_comment.execute(ws.id, ws.task.id, RAW, actor=actor)


def _status(ws: Workspace, actor: Actor) -> None:
    set_agent_status.execute(actor, ws.task.id, AgentStatus.WORKING, RAW)


def _ask(ws: Workspace, actor: Actor) -> None:
    request_approval.execute(actor, ws.id, ws.task.id, RAW, "Ship", "ask-1")


def _create(ws: Workspace, actor: Actor) -> None:
    create_task.execute(
        ws.id, ws.task.column_id, TaskData(title="New", description=RAW), actor=actor
    )


def _edit(ws: Workspace, actor: Actor) -> None:
    update_task.execute(ws.id, ws.task.id, TaskEdit(title="Renamed"), actor=actor)


def _check(ws: Workspace, actor: Actor) -> None:
    # Written straight to the row, so only the checklist change publishes.
    task_gateway.update_fields(ws.task.id, {"description": "- [ ] Ship"})
    change = ChecklistItemChange(0, "Ship", checked=True)
    set_checklist_item.execute(ws.id, ws.task.id, change, actor=actor)


def _move(ws: Workspace, actor: Actor) -> None:
    other = ColumnFactory.create(board=ws.task.column.board, name="Review")
    move_task.execute(ws.id, ws.task.id, other.id, actor=actor)


def _archive(ws: Workspace, actor: Actor) -> None:
    archive_task.execute(ws.id, ws.task.id, actor=actor)


def _unarchive(ws: Workspace, actor: Actor) -> None:
    archive_task.execute(ws.id, ws.task.id, actor=ws.person)
    WebhookDelivery.objects.all().delete()
    unarchive_task.execute(ws.id, ws.task.id, actor=actor)


def _unassign(ws: Workspace, actor: Actor) -> None:
    unassign_task.execute(ws.id, ws.task.id, Actor.agent(ws.worker.id), actor=actor)


def _assign_person(ws: Workspace, actor: Actor) -> None:
    someone = MembershipFactory.create(workspace_id=ws.id).user_id
    assign_task.execute(ws.id, ws.task.id, Actor.person(someone), actor=actor)


Action = Callable[[Workspace, Actor], None]

# (action, event, timeline kind, whether only an agent may do it)
CASES: list[tuple[Action, str, str, bool]] = [
    (_comment, "comment.added", "comment", False),
    (_status, "agent.status_changed", "status_changed", True),
    (_ask, "approval.requested", "approval_requested", True),
    (_create, "task.created", "created", False),
    (_edit, "task.edited", "edited", False),
    (_check, "task.edited", "edited", False),
    (_move, "task.moved", "moved", False),
    (_archive, "task.archived", "archived", False),
    (_unarchive, "task.unarchived", "unarchived", False),
    (_unassign, "task.unassigned", "unassigned", False),
    (_assign_person, "task.assigned", "assigned", False),
]
IDS = [case[1] for case in CASES]


def _actor(ws: Workspace, agent_only: bool) -> Actor:
    return Actor.agent(ws.worker.id) if agent_only else ws.person


@pytest.mark.integration
@pytest.mark.django_db
class TestOn:
    @pytest.mark.parametrize(("action", "event", "kind", "agent_only"), CASES, ids=IDS)
    def test_one_version_2_delivery_to_the_manager(
        self, ws: Workspace, action: Action, event: str, kind: str, agent_only: bool
    ) -> None:
        ws.turn(on=True)

        action(ws, _actor(ws, agent_only))

        [row] = ws.rows()
        assert (row.event, row.subscription_id, row.agent_id) == (
            event,
            ws.subscription.pk,
            ws.manager.id,
        )
        payload = row.payload
        assert (payload["version"], payload["event"]) == (2, event)
        assert payload["activity"]["kind"] == kind
        assert payload["actor"] == payload["activity"]["actor"]
        assert payload["event_id"] == row.event_id
        assert row.event_id == event_id(DispatchEvent(event), payload["activity"]["id"])
        assert payload["change"] is None
        assert payload["target_agents"] == []

    @pytest.mark.parametrize(("action", "event", "kind", "agent_only"), CASES, ids=IDS)
    def test_carries_no_secret(
        self, ws: Workspace, action: Action, event: str, kind: str, agent_only: bool
    ) -> None:
        ws.turn(on=True)

        action(ws, _actor(ws, agent_only))

        [row] = ws.rows()
        body = json.dumps(row.payload)
        secrets = (TEST_SECRET, ws.subscription.secret, AUTHORIZATION)
        for secret in (*secrets, ws.worker.webhook_url, ws.subscription.url):
            assert secret not in body

    @pytest.mark.parametrize(
        ("action", "where"),
        [(_comment, "text"), (_status, "text"), (_ask, "text")],
        ids=["comment", "status message", "question"],
    )
    def test_keeps_the_authored_text_as_written(
        self, ws: Workspace, action: Action, where: str
    ) -> None:
        ws.turn(on=True)

        action(ws, _actor(ws, agent_only=True))

        [row] = ws.rows()
        assert row.payload["activity"][where] == RAW

    def test_a_new_task_carries_its_description_as_written(self, ws: Workspace) -> None:
        ws.turn(on=True)

        _create(ws, ws.person)

        [row] = ws.rows()
        assert row.payload["task"]["description"] == RAW
        assert row.task_id == row.payload["task"]["id"] != ws.task.id

    def test_the_approval_request_hint_names_the_request(self, ws: Workspace) -> None:
        ws.turn(on=True)

        request = request_approval.execute(
            Actor.agent(ws.worker.id), ws.id, ws.task.id, "Ship it?", None, "ask-1"
        )

        [row] = ws.rows()
        assert row.payload["mcp"] == {
            "tool": "get_approval_request",
            "arguments": {"request_id": request.pk},
        }

    def test_a_task_event_hints_get_task(self, ws: Workspace) -> None:
        ws.turn(on=True)

        _comment(ws, ws.person)

        [row] = ws.rows()
        assert row.payload["mcp"] == {"tool": "get_task", "arguments": {"task_id": ws.task.id}}

    def test_a_move_into_a_trigger_column_stays_a_wake_up_event(self, ws: Workspace) -> None:
        ws.turn(on=True)
        trigger = ColumnFactory.create(board=ws.task.column.board, is_trigger=True)

        move_task.execute(ws.id, ws.task.id, trigger.id, actor=ws.person)

        assert [r.event for r in ws.rows()] == ["task.entered_trigger_column"]

    @pytest.mark.parametrize(
        ("action", "event"), [(_create, "task.created"), (_comment, "comment.added")]
    )
    def test_names_an_integration_as_the_actor(
        self, ws: Workspace, action: Action, event: str
    ) -> None:
        # K134.2: what an integration does reaches the manager in its name.
        integration = IntegrationFactory.create(column=ws.task.column, name="Sentry")
        ws.turn(on=True)

        action(ws, Actor.integration(integration.pk))

        [row] = ws.rows()
        expected = {"kind": "integration", "id": integration.pk, "name": "Sentry"}
        assert (row.event, row.payload["actor"]) == (event, expected)
        assert row.payload["activity"]["actor"] == expected

    def test_queues_the_delivery_on_commit(
        self, ws: Workspace, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        ws.turn(on=True)

        with django_capture_on_commit_callbacks(execute=True):
            _comment(ws, ws.person)

        [row] = ws.rows()
        [job] = OrmQ.objects.all()
        assert job.task["args"] == (str(row.dispatch_id),)


@pytest.mark.integration
@pytest.mark.django_db
class TestOff:
    @pytest.mark.parametrize(("action", "event", "kind", "agent_only"), CASES, ids=IDS)
    def test_sends_nothing_not_even_to_agents_with_a_webhook(
        self, ws: Workspace, action: Action, event: str, kind: str, agent_only: bool
    ) -> None:
        # The worker has its own webhook: these events never reached it
        # before K31.5.2 and still do not.
        action(ws, _actor(ws, agent_only))

        assert ws.rows() == []

    def test_an_absent_workspace_webhook_sends_nothing_either(self, ws: Workspace) -> None:
        ws.subscription.delete()

        _comment(ws, ws.person)

        assert ws.rows() == []


@pytest.mark.integration
@pytest.mark.django_db
class TestNoEcho:
    @pytest.mark.parametrize(("action", "event", "kind", "agent_only"), CASES, ids=IDS)
    def test_the_managers_own_action_is_not_sent_back_to_it(
        self, ws: Workspace, action: Action, event: str, kind: str, agent_only: bool
    ) -> None:
        ws.turn(on=True)
        ws.assign(ws.manager.id)
        WebhookDelivery.objects.all().delete()
        # Assigned too, so it may set its own status on the task.
        action(ws, Actor.agent(ws.manager.id))

        assert ws.rows() == []

    def test_another_agents_action_is_sent(self, ws: Workspace) -> None:
        ws.turn(on=True)

        _comment(ws, Actor.agent(ws.worker.id))

        [row] = ws.rows()
        assert row.payload["actor"] == {"kind": "agent", "id": ws.worker.id, "name": ws.worker.name}


@pytest.mark.integration
@pytest.mark.django_db
class TestOnlyCommittedChanges:
    def test_a_replayed_comment_is_sent_once(self, ws: Workspace) -> None:
        ws.turn(on=True)
        caller = FakeAgent(id=ws.worker.id, name=ws.worker.name, workspace_id=ws.id)
        arguments = {"task_id": ws.task.id, "text": RAW, "event_id": "c-1"}

        ADD_COMMENT.handler(caller, arguments)
        ADD_COMMENT.handler(caller, arguments)

        assert [r.event for r in ws.rows()] == ["comment.added"]

    @pytest.mark.parametrize(
        "action", [_status, _edit, _archive, _unassign, _ask], ids=lambda a: a.__name__
    )
    def test_a_replay_that_changes_nothing_sends_nothing(
        self, ws: Workspace, action: Action
    ) -> None:
        ws.turn(on=True)
        actor = Actor.agent(ws.worker.id)

        action(ws, actor)
        action(ws, actor)

        assert len(ws.rows()) == 1

    def test_a_rolled_back_change_leaves_no_delivery_and_no_job(
        self, ws: Workspace, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        ws.turn(on=True)

        with (
            django_capture_on_commit_callbacks(execute=True) as callbacks,
            pytest.raises(RuntimeError),
            transaction.atomic(),
        ):
            _comment(ws, ws.person)
            raise RuntimeError("the surrounding work failed")

        assert (ws.rows(), callbacks, OrmQ.objects.count()) == ([], [], 0)


@pytest.mark.integration
@pytest.mark.django_db
class TestUiAndMcpShareThePublish:
    def test_a_comment_from_the_tool_and_from_the_use_case_send_the_same_event(
        self, ws: Workspace
    ) -> None:
        ws.turn(on=True)
        worker = Actor.agent(ws.worker.id)
        caller = FakeAgent(id=ws.worker.id, name=ws.worker.name, workspace_id=ws.id)

        add_comment.execute(ws.id, ws.task.id, RAW, actor=worker)
        ADD_COMMENT.handler(caller, {"task_id": ws.task.id, "text": RAW, "event_id": "c-1"})

        ui, mcp = (row.payload for row in ws.rows())
        assert ui["activity"]["id"] != mcp["activity"]["id"]
        for payload in (ui, mcp):
            payload.pop("dispatch_id")
            payload.pop("created_at")
            payload.pop("event_id")
            payload["activity"].pop("id")
            payload["activity"].pop("created_at")
        assert ui == mcp


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateWithAssignee:
    """K178: create_task with an assignee sends what create_task and then
    assign_task would, once, however often the call is replayed."""

    def _create(self, ws: Workspace, actor: Actor, assignee: Actor) -> None:
        create_task.execute(
            ws.id,
            ws.task.column_id,
            TaskData(title="New"),
            agent_event(ws.worker.id, "create-1"),
            actor=actor,
            assignee=assignee,
        )

    def _targets(self, ws: Workspace) -> list[tuple[str, int | None, int, object]]:
        return [
            (r.event, r.subscription_id, r.agent_id, r.payload.get("target_agents"))
            for r in ws.rows()
        ]

    def test_replay_create_task_with_an_assignee_wakes_it_once(self, ws: Workspace) -> None:
        worker = Actor.agent(ws.worker.id)

        for _ in range(2):
            self._create(ws, ws.person, worker)

        assert self._targets(ws) == [("task.assigned", None, ws.worker.id, None)]

    def test_replay_with_the_workspace_webhook_on_tells_the_manager_once(
        self, ws: Workspace
    ) -> None:
        ws.turn(on=True)
        worker = Actor.agent(ws.worker.id)

        for _ in range(2):
            self._create(ws, ws.person, worker)

        target = [{"id": ws.worker.id, "name": ws.worker.name}]
        assert self._targets(ws) == [
            ("task.created", ws.subscription.pk, ws.manager.id, []),
            ("task.assigned", ws.subscription.pk, ws.manager.id, target),
        ]

    def test_assigning_yourself_wakes_no_one(self, ws: Workspace) -> None:
        worker = Actor.agent(ws.worker.id)

        self._create(ws, worker, worker)

        assert ws.rows() == []
