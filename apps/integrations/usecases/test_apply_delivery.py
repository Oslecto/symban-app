from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.boards.gateways import board_gateway
from apps.dispatches._dispatch_helpers import TEST_SECRET
from apps.dispatches.models import WebhookDelivery
from apps.integrations._delivery_helpers import (
    body_of,
    on_integration,
    preset_integration,
    provider_headers,
    signed_headers,
)
from apps.integrations._payload_helpers import real_payload
from apps.integrations.domain.deliveries import IncomingDelivery
from apps.integrations.domain.exceptions import DeliveryNotFound
from apps.integrations.factories import IntegrationDeliveryFactory
from apps.integrations.models import Integration, IntegrationDelivery, IntegrationGroup
from apps.integrations.usecases import apply_delivery, ingest_delivery
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Task, TaskAssignee
from apps.tasks.usecases import set_task_dependencies
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.boards.models import Column

SENTRY = "sentry_issue_created.json"
OPENED = "github_issues_opened.json"
EDITED = "github_issues_edited.json"
REOPENED = "github_issues_reopened.json"


@pytest.fixture
def integration(db: None) -> Integration:
    """On a board with three columns; tasks land in the first, the last one
    is done."""
    first = ColumnFactory.create(name="Inbox", position=0)
    ColumnFactory.create(board=first.board, name="Doing", position=1)
    ColumnFactory.create(board=first.board, name="Done", position=2)
    return on_integration(column=first, name="Sentry")


def _deliver(
    integration: Integration, title: str = "Disk full", group: str = "", **fields: Any
) -> IntegrationDelivery:
    return IntegrationDeliveryFactory.create(
        integration=integration,
        extracted={"title": title, "description": "On db-1", "group": group},
        **fields,
    )


def _row(delivery: IntegrationDelivery) -> IntegrationDelivery:
    return IntegrationDelivery.objects.get(pk=delivery.pk)


def _tasks(integration: Integration) -> list[Task]:
    return list(Task.objects.filter(board=integration.board).order_by("pk"))


def _done_column_id(integration: Integration) -> int:
    return integration.board.columns.order_by("position").last().pk  # type: ignore[union-attr] # the fixture made three


@pytest.mark.integration
@pytest.mark.django_db
class TestCreate:
    def test_creates_the_task_as_the_integration_and_logs_it(
        self, integration: Integration
    ) -> None:
        delivery = _deliver(integration)

        apply_delivery.execute(delivery.pk)

        [task] = _tasks(integration)
        assert (task.title, task.description, task.column_id) == (
            "Disk full",
            "On db-1",
            integration.column_id,
        )
        [(kind, actor, _, _)] = timeline(task.pk)
        assert (kind, actor) == ("created", Actor.integration(integration.pk))
        row = _row(delivery)
        assert (row.status, row.effect, row.task_id, row.extracted, row.reason) == (
            "applied",
            "created",
            task.pk,
            {},
            "",
        )
        assert row.applied_at is not None

    def test_replay_apply_delivery_creates_one_task(self, integration: Integration) -> None:
        delivery = _deliver(integration)

        apply_delivery.execute(delivery.pk)
        apply_delivery.execute(delivery.pk)

        assert len(_tasks(integration)) == 1
        assert activity_count() == 1
        assert _row(delivery).status == "applied"

    def test_a_grouped_delivery_points_its_group_at_the_new_task(
        self, integration: Integration
    ) -> None:
        apply_delivery.execute(_deliver(integration, group="db-1").pk)

        [task] = _tasks(integration)
        assert list(IntegrationGroup.objects.values_list("integration_id", "key", "task_id")) == [
            (integration.pk, "db-1", task.pk)
        ]

    def test_without_a_group_every_delivery_is_a_new_task(self, integration: Integration) -> None:
        apply_delivery.execute(_deliver(integration).pk)
        apply_delivery.execute(_deliver(integration).pk)

        assert len(_tasks(integration)) == 2
        assert IntegrationGroup.objects.count() == 0

    def test_a_delivery_that_is_gone_is_not_found(self, integration: Integration) -> None:
        delivery = _deliver(integration)
        delivery.delete()

        with pytest.raises(DeliveryNotFound):
            apply_delivery.execute(delivery.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestGroupBy:
    def test_idempotent_same_group_comments_once_per_delivery_and_creates_no_task(
        self, integration: Integration
    ) -> None:
        first = _deliver(integration, group="db-1")
        second = _deliver(integration, title="Disk full again", group="db-1")

        apply_delivery.execute(first.pk)
        apply_delivery.execute(second.pk)
        apply_delivery.execute(second.pk)

        [task] = _tasks(integration)
        assert [(kind, actor, text) for kind, actor, text, _ in timeline(task.pk)] == [
            ("created", Actor.integration(integration.pk), ""),
            ("comment", Actor.integration(integration.pk), "New occurrence: Disk full again"),
        ]
        assert (_row(second).effect, _row(second).task_id) == ("commented", task.pk)

    def test_a_done_task_is_reopened_into_the_integrations_column(
        self, integration: Integration
    ) -> None:
        task = TaskFactory.create(column_id=_done_column_id(integration), board=integration.board)
        IntegrationGroup.objects.create(integration=integration, key="db-1", task=task)

        apply_delivery.execute(_deliver(integration, group="db-1").pk)

        task.refresh_from_db()
        assert task.column_id == integration.column_id
        assert [(kind, text) for kind, _, text, _ in timeline(task.pk)] == [
            ("moved", ""),
            ("comment", "Reopened by a new occurrence: Disk full"),
        ]
        assert len(_tasks(integration)) == 1

    def test_a_done_task_starts_a_new_one_when_the_integration_says_new(
        self, integration: Integration
    ) -> None:
        Integration.objects.filter(pk=integration.pk).update(on_grouped_done="new")
        done = TaskFactory.create(column_id=_done_column_id(integration), board=integration.board)
        IntegrationGroup.objects.create(integration=integration, key="db-1", task=done)

        apply_delivery.execute(_deliver(integration, group="db-1").pk)

        new = _tasks(integration)[-1]
        assert new.pk != done.pk
        assert IntegrationGroup.objects.get(key="db-1").task_id == new.pk
        assert timeline(done.pk) == []

    def test_an_archived_task_is_never_reopened(self, integration: Integration) -> None:
        archived = TaskFactory.create(
            column=integration.column,
            board=integration.board,
            archived_at=timezone.now(),
            position=None,
        )
        IntegrationGroup.objects.create(integration=integration, key="db-1", task=archived)

        apply_delivery.execute(_deliver(integration, group="db-1").pk)

        new = _tasks(integration)[-1]
        assert new.pk != archived.pk
        assert IntegrationGroup.objects.get(key="db-1").task_id == new.pk


@pytest.mark.integration
@pytest.mark.django_db
class TestAssignee:
    def test_a_new_task_goes_to_the_integrations_agent_and_wakes_it(
        self, integration: Integration
    ) -> None:
        agent = AgentFactory.create(
            board=integration.board,
            webhook_url="https://agent.example/hook",
            webhook_secret=TEST_SECRET,
        )
        Integration.objects.filter(pk=integration.pk).update(assignee_agent=agent)

        apply_delivery.execute(_deliver(integration).pk)

        [task] = _tasks(integration)
        assert TaskAssignee.objects.filter(task=task, agent=agent).exists()
        assert [kind for kind, _, _, _ in timeline(task.pk)] == ["created", "assigned"]
        [sent] = WebhookDelivery.objects.filter(agent=agent)
        assert (sent.event, sent.payload["task"]["id"]) == ("task.assigned", task.pk)

    def test_an_assignee_that_cannot_take_it_still_leaves_the_task(
        self, integration: Integration
    ) -> None:
        agent = AgentFactory.create(board=integration.board, archived_at=timezone.now())
        Integration.objects.filter(pk=integration.pk).update(assignee_agent=agent)
        delivery = _deliver(integration)

        apply_delivery.execute(delivery.pk)

        [task] = _tasks(integration)
        assert not TaskAssignee.objects.filter(task=task).exists()
        row = _row(delivery)
        assert (row.status, row.task_id) == ("applied", task.pk)
        assert row.reason.startswith("Task created; not assigned: ")


@pytest.mark.integration
@pytest.mark.django_db
class TestFailed:
    def test_a_task_the_board_refuses_fails_the_delivery_with_no_effect(
        self, integration: Integration
    ) -> None:
        delivery = _deliver(integration, title="")

        apply_delivery.execute(delivery.pk)

        assert _tasks(integration) == []
        row = _row(delivery)
        assert (row.status, row.effect, row.task_id, row.extracted) == ("failed", "", None, {})
        assert row.reason == "Task title is required."

    def test_an_integration_turned_off_before_the_worker_applies_nothing(
        self, integration: Integration
    ) -> None:
        delivery = _deliver(integration)
        Integration.objects.filter(pk=integration.pk).update(enabled=False)

        apply_delivery.execute(delivery.pk)

        assert _tasks(integration) == []
        row = _row(delivery)
        assert (row.status, row.task_id, row.extracted, row.reason) == (
            "failed",
            None,
            {},
            "The integration was turned off before this delivery was applied.",
        )

    def test_replay_on_a_board_archived_before_the_worker_applies_nothing(
        self, integration: Integration
    ) -> None:
        # K157.3: an archived board's integration acts as turned off.
        delivery = _deliver(integration)
        board_gateway.set_archived(integration.board_id, a_person())

        apply_delivery.execute(delivery.pk)
        apply_delivery.execute(delivery.pk)

        assert _tasks(integration) == []
        row = _row(delivery)
        assert (row.status, row.task_id, row.extracted, row.reason) == (
            "failed",
            None,
            {},
            "The board was archived before this delivery was applied.",
        )
        assert Integration.objects.get(pk=integration.pk).enabled is True

    def test_replay_a_failed_delivery_stays_failed(self, integration: Integration) -> None:
        delivery = _deliver(integration, title="")

        apply_delivery.execute(delivery.pk)
        apply_delivery.execute(delivery.pk)

        assert (_row(delivery).status, _tasks(integration)) == ("failed", [])


def _act(
    integration: Integration, action: str, event: str, group: str = "db-1", title: str = "Disk full"
) -> IntegrationDelivery:
    return IntegrationDeliveryFactory.create(
        integration=integration,
        extracted={
            "title": title,
            "description": "On db-1",
            "group": group,
            "action": action,
            "event": event,
        },
    )


def _grouped(integration: Integration, column_id: int) -> Task:
    task = TaskFactory.create(column_id=column_id, board=integration.board)
    IntegrationGroup.objects.create(integration=integration, key="db-1", task=task)
    return task


def _column(integration: Integration, name: str) -> int:
    return integration.board.columns.get(name=name).pk


@pytest.mark.integration
@pytest.mark.django_db
class TestActions:
    def test_close_moves_the_open_task_to_the_last_column_and_says_why(
        self, integration: Integration
    ) -> None:
        task = _grouped(integration, integration.column_id)
        delivery = _act(integration, "close", "resolved")

        apply_delivery.execute(delivery.pk)

        task.refresh_from_db()
        assert task.column_id == _done_column_id(integration)
        assert [(kind, actor, text) for kind, actor, text, _ in timeline(task.pk)] == [
            ("moved", Actor.integration(integration.pk), ""),
            ("comment", Actor.integration(integration.pk), "Resolved: Disk full"),
        ]
        row = _row(delivery)
        assert (row.status, row.effect, row.task_id, row.reason) == (
            "applied",
            "closed",
            task.pk,
            "",
        )

    def test_closing_a_blocked_task_fails_the_delivery_with_no_effect(
        self, integration: Integration
    ) -> None:
        task = _grouped(integration, integration.column_id)
        dependency = TaskFactory.create(
            key="K230", column_id=integration.column_id, board=integration.board
        )
        set_task_dependencies.execute(
            integration.board.workspace_id, task.pk, [dependency.pk], actor=a_person()
        )
        entries = len(timeline(task.pk))
        delivery = _act(integration, "close", "resolved")

        apply_delivery.execute(delivery.pk)
        apply_delivery.execute(delivery.pk)

        task.refresh_from_db()
        assert (task.column_id, len(timeline(task.pk))) == (integration.column_id, entries)
        row = _row(delivery)
        assert (row.status, row.effect, row.task_id) == ("failed", "", None)
        assert row.reason == (
            f"{task.key} is blocked by K230. It can move right once K230 reaches Done, "
            "or after the dependency is removed (set_task_dependencies)."
        )

    def test_close_uses_the_integrations_closing_column(self, integration: Integration) -> None:
        doing = _column(integration, "Doing")
        Integration.objects.filter(pk=integration.pk).update(close_column_id=doing)
        task = _grouped(integration, integration.column_id)

        apply_delivery.execute(_act(integration, "close", "closed").pk)

        task.refresh_from_db()
        assert task.column_id == doing

    def test_replay_close_moves_and_comments_once(self, integration: Integration) -> None:
        task = _grouped(integration, integration.column_id)
        delivery = _act(integration, "close", "resolved")

        apply_delivery.execute(delivery.pk)
        apply_delivery.execute(delivery.pk)

        assert len(timeline(task.pk)) == 2

    def test_closing_a_closed_task_is_ignored(self, integration: Integration) -> None:
        task = _grouped(integration, _done_column_id(integration))
        delivery = _act(integration, "close", "resolved")

        apply_delivery.execute(delivery.pk)

        row = _row(delivery)
        assert (row.status, row.effect, row.task_id, row.reason, row.extracted) == (
            "ignored",
            "",
            task.pk,
            "The group's task is already closed.",
            {},
        )
        assert timeline(task.pk) == []

    def test_reopen_moves_a_closed_task_back_and_says_why(self, integration: Integration) -> None:
        task = _grouped(integration, _done_column_id(integration))
        delivery = _act(integration, "reopen", "unresolved")

        apply_delivery.execute(delivery.pk)

        task.refresh_from_db()
        assert task.column_id == integration.column_id
        assert [(kind, text) for kind, _, text, _ in timeline(task.pk)] == [
            ("moved", ""),
            ("comment", "Unresolved: Disk full"),
        ]
        assert (_row(delivery).status, _row(delivery).effect) == ("applied", "reopened")

    def test_a_task_in_the_closing_column_counts_as_closed(self, integration: Integration) -> None:
        doing = _column(integration, "Doing")
        Integration.objects.filter(pk=integration.pk).update(close_column_id=doing)
        task = _grouped(integration, doing)

        apply_delivery.execute(_act(integration, "reopen", "reopened").pk)

        task.refresh_from_db()
        assert task.column_id == integration.column_id

    def test_comment_comments_on_the_open_task(self, integration: Integration) -> None:
        task = _grouped(integration, integration.column_id)
        delivery = _act(integration, "comment", "assigned")

        apply_delivery.execute(delivery.pk)

        assert [(kind, text) for kind, _, text, _ in timeline(task.pk)] == [
            ("comment", "Assigned: Disk full")
        ]
        assert (_row(delivery).effect, _row(delivery).task_id) == ("commented", task.pk)

    @pytest.mark.parametrize("action", ["comment", "close", "reopen"])
    def test_without_the_groups_task_nothing_happens(
        self, integration: Integration, action: str
    ) -> None:
        delivery = _act(integration, action, "x")

        apply_delivery.execute(delivery.pk)

        assert _tasks(integration) == []
        row = _row(delivery)
        assert (row.status, row.effect, row.task_id) == ("ignored", "", None)

    def test_ignore_creates_nothing(self, integration: Integration) -> None:
        delivery = _act(integration, "ignore", "labeled", group="")

        apply_delivery.execute(delivery.pk)

        assert _tasks(integration) == []
        row = _row(delivery)
        assert (row.status, row.reason) == ("ignored", "The integration's rules ignore this event.")


def _mentions_text(integration: Integration) -> str:
    """A mention of nobody and one of a real agent of the board: from an
    integration, both are plain text (K115.2)."""
    agent = AgentFactory.create(workspace=integration.board.workspace, board=integration.board)
    return f"Ping @[x](agent:999999) and @[{agent.name}](agent:{agent.pk})"


@pytest.mark.integration
@pytest.mark.django_db
class TestMentions:
    def test_a_description_with_mentions_is_kept_literal_and_records_none(
        self, integration: Integration
    ) -> None:
        text = _mentions_text(integration)
        delivery = IntegrationDeliveryFactory.create(
            integration=integration,
            extracted={"title": "Disk full", "description": text, "group": ""},
        )

        apply_delivery.execute(delivery.pk)

        [task] = _tasks(integration)
        assert task.description == text
        [(kind, _, _, payload)] = timeline(task.pk)
        assert (kind, "mentions_added" in payload) == ("created", False)
        assert (_row(delivery).status, _row(delivery).reason) == ("applied", "")

    def test_replay_a_comment_with_mentions_comments_once_and_records_none(
        self, integration: Integration
    ) -> None:
        task = _grouped(integration, integration.column_id)
        text = _mentions_text(integration)
        delivery = _act(integration, "comment", "assigned", title=text)

        apply_delivery.execute(delivery.pk)
        apply_delivery.execute(delivery.pk)

        [(kind, _, comment, payload)] = timeline(task.pk)
        assert (kind, comment, payload) == ("comment", f"Assigned: {text}", {})
        assert _row(delivery).status == "applied"


def _receive(integration: Integration, payload: dict[str, object], **headers: str) -> None:
    """A delivery through the endpoint's use case, then the worker's job."""
    body = body_of(payload)
    incoming = IncomingDelivery(
        content_type="application/json",
        content_length=len(body),
        headers=provider_headers(integration.preset, body, **headers),
    )
    ingest_delivery.execute(integration.public_id, incoming, lambda: body)
    newest = IntegrationDelivery.objects.filter(integration=integration).first()
    apply_delivery.execute(newest.pk)  # type: ignore[union-attr] # just received


@pytest.fixture
def board_columns(db: None) -> "Column":
    first = ColumnFactory.create(name="Inbox", position=0)
    ColumnFactory.create(board=first.board, name="Doing", position=1)
    ColumnFactory.create(board=first.board, name="Pronto", position=2)
    return first


@pytest.mark.integration
@pytest.mark.django_db
class TestPresetFlows:
    def test_a_sentry_issue_lives_on_one_task(self, board_columns: "Column") -> None:
        sentry = preset_integration("sentry", column=board_columns, name="Sentry")
        issue = {"Sentry-Hook-Resource": "issue"}

        _receive(sentry, real_payload(SENTRY), **issue, **{"Request-ID": "r1"})
        _receive(sentry, real_payload(SENTRY), **issue, **{"Request-ID": "r2"})
        [task] = _tasks(sentry)
        assert task.title.startswith("PYTHON-Y: Error generated with event_id")
        _receive(sentry, real_payload(SENTRY, action="resolved"), **issue, **{"Request-ID": "r3"})
        task.refresh_from_db()
        assert task.column_id == _column(sentry, "Pronto")
        _receive(sentry, real_payload(SENTRY, action="unresolved"), **issue, **{"Request-ID": "r4"})
        task.refresh_from_db()

        assert task.column_id == board_columns.pk
        assert [text for kind, _, text, _ in timeline(task.pk) if kind == "comment"] == [
            "New occurrence: " + task.title,
            "Resolved: " + task.title,
            "Unresolved: " + task.title,
        ]
        assert list(
            IntegrationDelivery.objects.filter(integration=sentry)
            .order_by("pk")
            .values_list("effect", flat=True)
        ) == ["created", "commented", "closed", "reopened"]

    def test_a_github_issue_follows_its_rules(self, board_columns: "Column") -> None:
        github = preset_integration("github_issues", column=board_columns, name="GitHub")

        for n, (name, action) in enumerate(
            [
                (OPENED, "opened"),
                (EDITED, "edited"),
                (OPENED, "closed"),
                (REOPENED, "reopened"),
                (OPENED, "labeled"),
            ]
        ):
            _receive(
                github,
                real_payload(name, action=action),
                **{"X-GitHub-Event": "issues", "X-GitHub-Delivery": f"d{n}"},
            )

        [task] = _tasks(github)
        assert (task.title, task.column_id) == (
            "Hello-World#1: Spelling error in the README file",
            board_columns.pk,
        )
        assert list(
            IntegrationDelivery.objects.filter(integration=github)
            .order_by("pk")
            .values_list("status", "effect")
        ) == [
            ("applied", "created"),
            ("applied", "commented"),
            ("applied", "closed"),
            ("applied", "reopened"),
            ("ignored", ""),
        ]

    @pytest.mark.parametrize(
        ("preset", "name", "title"),
        [
            ("typeform", "typeform_form_response.json", "Webhooks example: new response"),
            ("tally", "tally_form_response.json", "Webhook payload: new response"),
        ],
    )
    def test_every_form_response_is_a_new_task_with_its_answers(
        self, board_columns: "Column", preset: str, name: str, title: str
    ) -> None:
        form = preset_integration(preset, column=board_columns)
        second = real_payload(name)
        key = "event_id" if preset == "typeform" else "eventId"
        second[key] = "another-response"

        _receive(form, real_payload(name))
        _receive(form, second)

        tasks = _tasks(form)
        assert [task.title for task in tasks] == [title, title]
        assert ": " in tasks[0].description.split("\n")[0]


def _move(
    integration: Integration, column_id: int, event: str = "agent_connected", group: str = "db-1"
) -> IntegrationDelivery:
    """A delivery its rules turned into a move (K326.4), received at noon UTC."""
    return IntegrationDeliveryFactory.create(
        integration=integration,
        created_at=datetime(2026, 11, 22, 12, 0, tzinfo=UTC),
        extracted={
            "title": "ana@example.com",
            "description": "",
            "group": group,
            "action": "move",
            "event": event,
            "move_to": str(column_id),
        },
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveRule:
    def test_moves_the_groups_task_forward_as_the_integration_and_says_when(
        self, integration: Integration
    ) -> None:
        task = _grouped(integration, integration.column_id)
        delivery = _move(integration, _column(integration, "Doing"))

        apply_delivery.execute(delivery.pk)

        task.refresh_from_db()
        assert task.column_id == _column(integration, "Doing")
        assert [(kind, actor, text) for kind, actor, text, _ in timeline(task.pk)] == [
            ("moved", Actor.integration(integration.pk), ""),
            (
                "comment",
                Actor.integration(integration.pk),
                "agent_connected on 2026-11-22 12:00 UTC",
            ),
        ]
        row = _row(delivery)
        assert (row.status, row.effect, row.task_id, row.reason, row.extracted) == (
            "applied",
            "moved",
            task.pk,
            "",
            {},
        )

    def test_idempotent_move_delivery(self, integration: Integration) -> None:
        task = _grouped(integration, integration.column_id)
        delivery = _move(integration, _column(integration, "Doing"))

        apply_delivery.execute(delivery.pk)
        apply_delivery.execute(delivery.pk)

        assert [kind for kind, _, _, _ in timeline(task.pk)] == ["moved", "comment"]

    @pytest.mark.parametrize("at", ["Doing", "Done"])
    def test_a_task_at_or_past_the_column_stays(self, integration: Integration, at: str) -> None:
        task = _grouped(integration, _column(integration, at))
        delivery = _move(integration, _column(integration, "Doing"))

        apply_delivery.execute(delivery.pk)

        task.refresh_from_db()
        assert task.column_id == _column(integration, at)
        assert timeline(task.pk) == []
        row = _row(delivery)
        assert (row.status, row.effect, row.task_id, row.reason) == (
            "ignored",
            "",
            task.pk,
            "Already at or past Doing.",
        )

    def test_without_the_groups_task_it_creates_one_in_the_column(
        self, integration: Integration
    ) -> None:
        agent = AgentFactory.create(workspace=integration.board.workspace, board=integration.board)
        Integration.objects.filter(pk=integration.pk).update(assignee_agent=agent)
        delivery = _move(integration, _column(integration, "Doing"), event="first_card")

        apply_delivery.execute(delivery.pk)

        [task] = _tasks(integration)
        assert (task.title, task.column_id) == ("ana@example.com", _column(integration, "Doing"))
        assert list(TaskAssignee.objects.values_list("task_id", "agent_id")) == [
            (task.pk, agent.pk)
        ]
        assert IntegrationGroup.objects.get(key="db-1").task_id == task.pk
        assert (_row(delivery).status, _row(delivery).effect) == ("applied", "created")

    def test_an_archived_task_is_left_alone_and_not_recreated(
        self, integration: Integration
    ) -> None:
        task = _grouped(integration, integration.column_id)
        Task.objects.filter(pk=task.pk).update(archived_at=timezone.now(), position=None)
        delivery = _move(integration, _column(integration, "Doing"))

        apply_delivery.execute(delivery.pk)

        assert _tasks(integration) == [task]
        task.refresh_from_db()
        assert task.column_id == integration.column_id
        row = _row(delivery)
        assert (row.status, row.reason) == ("ignored", "The group's task is archived.")

    def test_a_column_removed_from_the_board_fails_the_delivery(
        self, integration: Integration
    ) -> None:
        task = _grouped(integration, integration.column_id)
        other = ColumnFactory.create(name="Elsewhere")
        delivery = _move(integration, other.pk)

        apply_delivery.execute(delivery.pk)

        task.refresh_from_db()
        assert (task.column_id, timeline(task.pk)) == (integration.column_id, [])
        row = _row(delivery)
        assert (row.status, row.effect, row.reason) == (
            "failed",
            "",
            "The rule's column no longer exists.",
        )


def _event_rules(integration: Integration) -> Integration:
    """A generic JSON integration grouped by user, reading `event`, as the
    onboarding board's (K326): sign-up into Inbox, the milestones forward."""
    Integration.objects.filter(pk=integration.pk).update(
        title_template="{email}",
        group_by_template="{user_id}",
        action_path="event",
        action_rules={
            "signup": {"move_to": integration.column_id},
            "agent_connected": {"move_to": _column(integration, "Doing")},
            "first_card": {"move_to": _column(integration, "Done")},
        },
    )
    integration.refresh_from_db()
    return integration


def _post(integration: Integration, event: str) -> str:
    """A signed generic JSON delivery through the endpoint's use case, then
    the worker's job; its X-Request-Id keys it as the emitter would."""
    body = body_of({"event": event, "user_id": 42, "email": "ana@example.com"})
    incoming = IncomingDelivery(
        content_type="application/json",
        content_length=len(body),
        headers=signed_headers(body, request_id=f"onb-{event}-42"),
    )
    outcome = ingest_delivery.execute(integration.public_id, incoming, lambda: body)
    newest = IntegrationDelivery.objects.filter(integration=integration).first()
    apply_delivery.execute(newest.pk)  # type: ignore[union-attr] # just received
    return outcome.value


@pytest.mark.integration
@pytest.mark.django_db
class TestEventRulesFlow:
    def test_events_in_order_walk_one_task_forward(self, integration: Integration) -> None:
        _event_rules(integration)

        for event in ("signup", "agent_connected", "first_card"):
            _post(integration, event)

        [task] = _tasks(integration)
        assert (task.title, task.column_id) == ("ana@example.com", _done_column_id(integration))
        assert list(IntegrationDelivery.objects.order_by("pk").values_list("status", "effect")) == [
            ("applied", "created"),
            ("applied", "moved"),
            ("applied", "moved"),
        ]

    def test_out_of_order_the_furthest_event_wins(self, integration: Integration) -> None:
        _event_rules(integration)

        for event in ("first_card", "agent_connected", "signup"):
            _post(integration, event)

        [task] = _tasks(integration)
        assert task.column_id == _done_column_id(integration)
        assert list(
            IntegrationDelivery.objects.order_by("pk").values_list("status", flat=True)
        ) == [
            "applied",
            "ignored",
            "ignored",
        ]

    def test_a_task_moved_back_by_hand_is_not_moved_again_by_a_redelivery(
        self, integration: Integration
    ) -> None:
        _event_rules(integration)
        _post(integration, "signup")
        _post(integration, "agent_connected")
        [task] = _tasks(integration)
        Task.objects.filter(pk=task.pk).update(column_id=integration.column_id)

        outcome = _post(integration, "agent_connected")

        task.refresh_from_db()
        assert (outcome, task.column_id) == ("duplicate", integration.column_id)

    def test_an_event_without_a_rule_is_ignored(self, integration: Integration) -> None:
        _event_rules(integration)

        _post(integration, "unknown")

        assert _tasks(integration) == []
        assert IntegrationDelivery.objects.get().status == "ignored"
