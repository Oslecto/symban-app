"""K210: card_written goes out once per write on a card (create, move,
update, comment, agent status, assign), through the tasks use cases
themselves, with is_first_agent_write_in_workspace true once per workspace."""

from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.analytics.domain.card_writes import CardAction
from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.models import Milestone, OutboxEvent
from apps.analytics.usecases import record_card_written
from apps.boards._column_helpers import new_board
from apps.boards.gateways import board_gateway
from apps.boards.usecases import remove_column
from apps.integrations.factories import EmailIntegrationFactory, IntegrationFactory
from apps.lifecycle._onboarding_helpers import (
    a_signed_up_owner,
    milestone_events,
    onboarding_events,
    onboarding_on,
)
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.gateways import task_gateway
from apps.tasks.usecases import (
    add_comment,
    assign_task,
    create_task,
    move_task,
    move_tasks,
    set_agent_status,
    transition_task,
    update_task,
)
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory
from core import request_credential

if TYPE_CHECKING:
    from apps.integrations.models import Integration

# The broker behind the onboarding events' jobs: a third party, faked at
# the call (CLAUDE.md, "Mock policy").
ONBOARDING_QUEUE = "apps.lifecycle.gateways.onboarding_event_gateway.async_task"


def _sent() -> list[dict[str, Any]]:
    """The card_written payloads, oldest first. Any: Amplitude's JSON shape."""
    return [
        row.payload
        for row in OutboxEvent.objects.order_by("pk")
        if row.payload["event_type"] == "card_written"
    ]


def _actions() -> list[str]:
    return [payload["event_properties"]["action"] for payload in _sent()]


class Board:
    """A To do / Doing / Done board "Roadmap" of workspace "Acme", with its
    owner, a member and an agent "Dev" on it."""

    def __init__(self) -> None:
        workspace_id = WorkspaceFactory.create(name="Acme").id
        self.workspace_id, self.board_id, self.columns = new_board(workspace_id, "Roadmap")
        self.owner_id = MembershipFactory.create(workspace_id=workspace_id, role=Role.OWNER).user_id
        self.person = Actor.person(MembershipFactory.create(workspace_id=workspace_id).user_id)
        self.agent = Actor.agent(AgentFactory.create(workspace_id=workspace_id, name="Dev").id)

    def task(self, actor: Actor | None = None) -> int:
        return create_task.execute(
            self.workspace_id, self.columns[0], TaskData(title="T"), actor=actor or self.person
        ).id


def _integration_task(integration: "Integration") -> None:
    """A card the integration writes in its own column, as a delivery does."""
    create_task.execute(
        integration.board.workspace_id,
        integration.column_id,
        TaskData(title="T"),
        actor=Actor.integration(integration.id),
    )


@pytest.fixture
def board(db: None) -> Board:
    return Board()


@pytest.mark.integration
@pytest.mark.django_db
class TestEachWrite:
    def test_a_person_creating_a_card_sends_its_ids_from_the_web(
        self, board: Board, amplitude_on: str
    ) -> None:
        task_id = board.task()

        [payload] = _sent()
        assert (payload["user_id"], payload.get("device_id")) == (str(board.person.id), None)
        assert payload["event_properties"] == {
            "board_id": board.board_id,
            "task_id": task_id,
            "action": "create",
            "actor_kind": "person",
            "source": "web",
            "is_first_agent_write_in_workspace": False,
            "workspace_id": board.workspace_id,
            "workspace_name": "Acme",
            "board_name": "Roadmap",
        }

    def test_move_update_comment_and_assign_each_send_one(
        self, board: Board, amplitude_on: str
    ) -> None:
        task_id = board.task()
        ws, person = board.workspace_id, board.person

        move_task.execute(ws, task_id, board.columns[1], actor=person)
        update_task.execute(ws, task_id, TaskEdit(title="New"), actor=person)
        add_comment.execute(ws, task_id, "Hi", actor=person)
        assign_task.execute(ws, task_id, board.agent, actor=person)

        assert _actions() == ["create", "move", "update", "comment", "assign"]

    def test_an_agent_setting_its_status_sends_agent_status_over_mcp(
        self, board: Board, amplitude_on: str
    ) -> None:
        task_id = board.task()
        assign_task.execute(board.workspace_id, task_id, board.agent, actor=board.person)

        set_agent_status.execute(board.agent, task_id, AgentStatus.WORKING)

        payload = _sent()[-1]
        assert payload["user_id"] == str(board.owner_id)
        assert payload["event_properties"] | {"workspace_id": 0} == {
            "board_id": board.board_id,
            "task_id": task_id,
            "action": "agent_status",
            "actor_kind": "agent",
            "agent_id": board.agent.id,
            "source": "mcp",
            "is_first_agent_write_in_workspace": True,
            "workspace_id": 0,
            "workspace_name": "Acme",
            "board_name": "Roadmap",
            "agent_name": "Dev",
        }

    def test_writes_that_change_nothing_send_nothing(self, board: Board, amplitude_on: str) -> None:
        task_id = board.task()
        ws, person = board.workspace_id, board.person
        assign_task.execute(ws, task_id, board.agent, actor=person)
        set_agent_status.execute(board.agent, task_id, AgentStatus.WORKING)
        before = len(_sent())

        move_task.execute(ws, task_id, board.columns[0], 0, actor=person)
        update_task.execute(ws, task_id, TaskEdit(title="T"), actor=person)
        assign_task.execute(ws, task_id, board.agent, actor=person)
        set_agent_status.execute(board.agent, task_id, AgentStatus.WORKING)

        assert len(_sent()) == before

    def test_removing_a_column_moves_its_cards_without_an_event(
        self, board: Board, amplitude_on: str
    ) -> None:
        board.task()
        before = len(_sent())

        remove_column.execute(
            board.workspace_id, board.columns[0], board.columns[1], actor=board.person
        )

        assert len(_sent()) == before

    def test_nothing_is_stored_with_analytics_off(self, board: Board) -> None:
        board.task()

        assert not OutboxEvent.objects.exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestWhoWrites:
    def test_an_agent_over_oauth_counts_under_the_person_behind_it(
        self, board: Board, amplitude_on: str
    ) -> None:
        auth = AuthContext.for_oauth(board.workspace_id, 1, person_id=board.person.id)

        with request_credential.bound(auth):
            board.task(actor=board.agent)

        [payload] = _sent()
        assert (payload["user_id"], payload.get("device_id")) == (str(board.person.id), None)
        assert payload["event_properties"]["agent_id"] == board.agent.id

    def test_an_agent_token_counts_under_the_workspaces_oldest_owner(
        self, board: Board, amplitude_on: str
    ) -> None:
        # No credential bound: an agent token, which has no person behind it.
        MembershipFactory.create(workspace_id=board.workspace_id, role=Role.OWNER)

        board.task(actor=board.agent)

        [payload] = _sent()
        assert (payload["user_id"], payload.get("device_id")) == (str(board.owner_id), None)
        assert (
            payload["event_properties"]["actor_kind"],
            payload["event_properties"]["agent_id"],
        ) == ("agent", board.agent.id)

    def test_an_agent_of_a_workspace_without_an_owner_counts_as_its_own_device(
        self, db: None, amplitude_on: str
    ) -> None:
        workspace_id, _, columns = new_board()
        agent = Actor.agent(AgentFactory.create(workspace_id=workspace_id).id)

        create_task.execute(workspace_id, columns[0], TaskData(title="T"), actor=agent)

        [payload] = _sent()
        assert ("user_id" in payload, payload["device_id"]) == (False, f"agent-{agent.id}")

    def test_an_email_integration_writes_from_email(self, db: None, amplitude_on: str) -> None:
        integration = EmailIntegrationFactory.create()

        _integration_task(integration)

        [payload] = _sent()
        assert payload["device_id"] == f"integration-{integration.id}"
        assert (
            payload["event_properties"]["actor_kind"],
            payload["event_properties"]["source"],
        ) == ("integration", "email")

    def test_an_integration_counts_under_the_workspaces_oldest_owner(
        self, db: None, amplitude_on: str
    ) -> None:
        integration = IntegrationFactory.create()
        workspace_id = integration.board.workspace_id
        owner_id = MembershipFactory.create(workspace_id=workspace_id, role=Role.OWNER).user_id
        MembershipFactory.create(workspace_id=workspace_id, role=Role.OWNER)

        _integration_task(integration)

        [payload] = _sent()
        assert (payload.get("user_id"), payload.get("device_id")) == (str(owner_id), None)
        assert (
            payload["event_properties"]["actor_kind"],
            payload["event_properties"]["source"],
        ) == ("integration", "integration")

    def test_a_webhook_integration_writes_from_integration(
        self, db: None, amplitude_on: str
    ) -> None:
        _integration_task(IntegrationFactory.create())

        assert _sent()[0]["event_properties"]["source"] == "integration"


@pytest.mark.integration
@pytest.mark.django_db
class TestNames:
    def test_the_names_are_the_ones_of_when_the_card_was_written(
        self, board: Board, amplitude_on: str
    ) -> None:
        board.task(actor=board.agent)

        board_gateway.rename_board(board.board_id, "Later")

        [payload] = _sent()
        assert {
            key: payload["event_properties"][key]
            for key in ("workspace_name", "board_name", "agent_name")
        } == {"workspace_name": "Acme", "board_name": "Roadmap", "agent_name": "Dev"}

    def test_an_integration_sends_no_agent_name(self, db: None, amplitude_on: str) -> None:
        integration = IntegrationFactory.create()

        _integration_task(integration)

        [payload] = _sent()
        assert payload["event_properties"]["board_name"] == integration.board.name
        assert "agent_name" not in payload["event_properties"]


@pytest.mark.integration
@pytest.mark.django_db
class TestFirstAgentWrite:
    def test_only_the_first_agent_write_of_the_workspace_is_first(
        self, board: Board, amplitude_on: str
    ) -> None:
        other_agent = Actor.agent(AgentFactory.create(workspace_id=board.workspace_id).id)
        board.task()

        board.task(actor=board.agent)
        board.task(actor=other_agent)
        board.task(actor=board.agent)

        assert [p["event_properties"]["is_first_agent_write_in_workspace"] for p in _sent()] == [
            False,
            True,
            False,
            False,
        ]

    def test_each_workspace_has_its_own_first(self, board: Board, amplitude_on: str) -> None:
        other = Board()

        board.task(actor=board.agent)
        other.task(actor=other.agent)

        assert [p["event_properties"]["is_first_agent_write_in_workspace"] for p in _sent()] == [
            True,
            True,
        ]

    def test_the_milestone_is_claimed_with_analytics_off(self, board: Board) -> None:
        board.task(actor=board.agent)

        assert set(Milestone.objects.values_list("kind", "subject_id")) == {
            ("workspace_first_agent_write", board.workspace_id)
        }
        assert not OutboxEvent.objects.exists()

    def test_a_person_write_claims_no_first_agent_write(
        self, board: Board, amplitude_on: str
    ) -> None:
        board.task()

        # Only the workspace group's (K274), which any first write claims.
        assert not Milestone.objects.filter(kind=MilestoneKind.WORKSPACE_FIRST_AGENT_WRITE).exists()

    def test_after_the_first_an_agent_write_costs_one_lookup(
        self, board: Board, amplitude_on: str
    ) -> None:
        task_id = board.task(actor=board.agent)

        with CaptureQueriesContext(connection) as queries:
            record_card_written.execute(
                board.workspace_id, board.board_id, task_id, CardAction.UPDATE, board.agent
            )

        # The milestone lookup, the owner an agent token counts under, the
        # workspace's, the board's and the agent's names (K261), the outbox
        # insert and the workspace group's milestone, already claimed (K274).
        assert len(queries) == 7, [q["sql"] for q in queries]

    def test_with_analytics_off_an_agent_write_reads_no_names(self, board: Board) -> None:
        task_id = board.task(actor=board.agent)

        with CaptureQueriesContext(connection) as queries:
            record_card_written.execute(
                board.workspace_id, board.board_id, task_id, CardAction.UPDATE, board.agent
            )

        # Only the milestone lookup.
        assert len(queries) == 1, [q["sql"] for q in queries]


@pytest.mark.integration
@pytest.mark.django_db
class TestReplay:
    def test_replay_of_create_task_sends_one_event(self, board: Board, amplitude_on: str) -> None:
        event = agent_event(board.agent.id, "create-1")
        for _ in range(2):
            create_task.execute(
                board.workspace_id,
                board.columns[0],
                TaskData(title="T"),
                event,
                actor=board.agent,
            )

        assert _actions() == ["create"]

    def test_replay_of_add_comment_sends_one_event(self, board: Board, amplitude_on: str) -> None:
        task_id = board.task()
        event = agent_event(board.agent.id, "comment-1")
        for _ in range(2):
            add_comment.execute(board.workspace_id, task_id, "Hi", actor=board.agent, event=event)

        assert _actions() == ["create", "comment"]

    def test_replay_of_move_tasks_sends_one_event_per_card_and_action(
        self, board: Board, amplitude_on: str
    ) -> None:
        tasks = [board.task(), board.task()]
        event = agent_event(board.agent.id, "move-1")
        for _ in range(2):
            move_tasks.execute(
                board.workspace_id,
                tasks,
                board.columns[1],
                None,
                "Go",
                actor=board.agent,
                event=event,
            )

        assert [
            (p["event_properties"]["task_id"], p["event_properties"]["action"]) for p in _sent()
        ] == [
            (tasks[0], "create"),
            (tasks[1], "create"),
            (tasks[0], "comment"),
            (tasks[0], "move"),
            (tasks[1], "comment"),
            (tasks[1], "move"),
        ]

    def test_replay_of_transition_task_sends_each_action_once(
        self, board: Board, amplitude_on: str
    ) -> None:
        task_id = board.task()
        assign_task.execute(board.workspace_id, task_id, board.agent, actor=board.person)
        event = agent_event(board.agent.id, "transition-1")
        for _ in range(2):
            transition_task.execute(
                board.workspace_id,
                task_id,
                board.columns[1],
                "Done here",
                actor=board.agent,
                event=event,
                status=AgentStatus.STOPPED,
            )

        assert _actions() == ["create", "assign", "comment", "move", "agent_status"]

    def test_replay_of_an_agent_token_write_sends_one_event_with_its_names(
        self, board: Board, amplitude_on: str
    ) -> None:
        task_id = board.task()
        event = agent_event(board.agent.id, "comment-names-1")
        for _ in range(2):
            add_comment.execute(board.workspace_id, task_id, "Hi", actor=board.agent, event=event)

        [_, payload] = _sent()
        assert payload["user_id"] == str(board.owner_id)
        assert (
            payload["event_properties"]["action"],
            payload["event_properties"]["agent_name"],
        ) == ("comment", "Dev")


@pytest.mark.integration
@pytest.mark.django_db
class TestOnboardingEvent:
    """K326.6: the workspace's first agent write announces `first_card` to
    each person whose sign-up into it was announced, analytics on or off."""

    def test_the_first_agent_write_announces_it(self, board: Board, settings: Any) -> None:
        onboarding_on(settings)
        owner_id = a_signed_up_owner(board.workspace_id)

        board.task(actor=board.agent)

        assert milestone_events() == [("first_card", owner_id, board.workspace_id)]

    def test_a_person_write_announces_nothing(self, board: Board, settings: Any) -> None:
        onboarding_on(settings)
        a_signed_up_owner(board.workspace_id)

        board.task()

        assert milestone_events() == []

    def test_idempotent_first_card_onboarding_event(self, board: Board, settings: Any) -> None:
        onboarding_on(settings)
        a_signed_up_owner(board.workspace_id)
        task_id = board.task(actor=board.agent)

        board.task(actor=board.agent)
        record_card_written.execute(
            board.workspace_id, board.board_id, task_id, CardAction.UPDATE, board.agent
        )

        assert len(milestone_events()) == 1


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_a_broken_queue_never_fails_the_agents_write(settings: Any) -> None:
    """The event's job is queued on commit, robust: the card stays and the
    row stays pending for the sweep."""
    onboarding_on(settings)
    board = Board()
    a_signed_up_owner(board.workspace_id)

    with patch(ONBOARDING_QUEUE, side_effect=ConnectionError("broker down")):
        task_id = board.task(actor=board.agent)

    assert task_gateway.get_task(task_id).column_id == board.columns[0]
    assert [status for kind, *_, status in onboarding_events() if kind != "signup"] == ["pending"]
