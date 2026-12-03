from typing import TYPE_CHECKING, Any

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.integrations.factories import IntegrationFactory
from apps.tasks._status_via_helpers import oauth_auth, token_auth
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.statuses import AgentStatus, StatusVia, ViaKind
from apps.tasks.domain.timeline import SYSTEM_AUTHOR, ActivityAuthor, ActivityEntry
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import activity_gateway
from apps.tasks.usecases import (
    add_comment,
    assign_task,
    list_activity,
    set_agent_status,
    update_task,
)
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory
from core import request_credential

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _workspace_id(task: "Task") -> int:
    return task.column.board.workspace_id


@pytest.mark.integration
@pytest.mark.django_db
class TestListActivity:
    def test_oldest_first_with_who_did_it(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        ana = MembershipFactory.create(workspace_id=workspace_id, user__first_name="Ana").user
        coder = AgentFactory.create(workspace_id=workspace_id, name="Coder")
        assign_task.execute(
            workspace_id, task.id, Actor.agent(coder.id), actor=Actor.person(ana.pk)
        )
        set_agent_status.execute(Actor.agent(coder.id), task.id, AgentStatus.WORKING)
        add_comment.execute(workspace_id, task.id, "Started", actor=Actor.agent(coder.id))

        entries = list_activity.execute(workspace_id, task.id)

        assert [(e.kind, e.author.name, e.text) for e in entries] == [
            (ActivityKind.ASSIGNED, "Ana", ""),
            (ActivityKind.STATUS_CHANGED, "Coder", ""),
            (ActivityKind.COMMENT, "Coder", "Started"),
        ]
        assert entries[0].payload == {
            "assignee": {"kind": "agent", "id": coder.id, "name": "Coder"}
        }

    def test_the_limit_keeps_the_newest_still_oldest_first(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        person = Actor.person(UserFactory.create().pk)
        for text in ("one", "two", "three"):
            add_comment.execute(workspace_id, task.id, text, actor=person)

        entries = list_activity.execute(workspace_id, task.id, limit=2)

        assert [entry.text for entry in entries] == ["two", "three"]

    def test_the_system_writes_as_symban(self, task: "Task") -> None:
        activity_gateway.record(task.id, ActivityKind.STATUS_CHANGED, None, text="HTTP 500")

        [entry] = list_activity.execute(_workspace_id(task), task.id)

        assert (entry.author, entry.text) == (SYSTEM_AUTHOR, "HTTP 500")

    def test_a_deleted_author_keeps_the_entry(self, task: "Task") -> None:
        user = UserFactory.create()
        add_comment.execute(_workspace_id(task), task.id, "Bye", actor=Actor.person(user.pk))
        user.delete()

        [entry] = list_activity.execute(_workspace_id(task), task.id)

        assert (entry.author.kind, entry.author.id, entry.author.name, entry.text) == (
            "person",
            None,
            "Deleted person",
            "Bye",
        )

    def test_an_integration_writes_as_itself(self, task: "Task") -> None:
        # K134.2: its own kind and name, no color (the timeline tags it).
        integration = IntegrationFactory.create(column=task.column, name="Sentry")
        add_comment.execute(
            _workspace_id(task), task.id, "New occurrence", actor=Actor.integration(integration.pk)
        )

        [entry] = list_activity.execute(_workspace_id(task), task.id)

        assert entry.author == ActivityAuthor(
            kind="integration", id=integration.pk, name="Sentry", initials="S", color=""
        )

    def test_a_deleted_integration_keeps_the_entry(self, task: "Task") -> None:
        integration = IntegrationFactory.create(column=task.column)
        add_comment.execute(
            _workspace_id(task), task.id, "Seen", actor=Actor.integration(integration.pk)
        )
        integration.delete()

        [entry] = list_activity.execute(_workspace_id(task), task.id)

        assert (entry.author.kind, entry.author.id, entry.author.name, entry.text) == (
            "integration",
            None,
            "Deleted integration",
            "Seen",
        )

    def test_a_task_of_another_workspace_reads_as_missing(self, task: "Task") -> None:
        with pytest.raises(TaskNotFound):
            list_activity.execute(WorkspaceFactory.create().id, task.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestMentionNames:
    def test_each_mention_is_named_as_it_is_now(self, task: "Task") -> None:
        workspace_id = _workspace_id(task)
        coder = AgentFactory.create(board=task.column.board, name="Coder")
        membership = MembershipFactory.create(workspace_id=workspace_id, user__first_name="Bia")
        text = f"@[Coder](agent:{coder.pk}) @[Bia](person:{membership.user_id})"
        add_comment.execute(workspace_id, task.id, text, actor=Actor.agent(coder.pk))
        update_task.execute(
            workspace_id, task.id, TaskEdit(description=text), actor=Actor.agent(coder.pk)
        )
        coder.name = "Builder"
        coder.save()
        membership.delete()

        comment, edited = list_activity.execute(workspace_id, task.id)

        named = [
            {"kind": "agent", "id": coder.pk, "name": "Builder"},
            {"kind": "person", "id": membership.user_id, "name": None},
        ]
        assert comment.payload == {"mentions": named}
        assert edited.payload == {"fields": ["description"], "mentions_added": named}

    def test_entries_without_mentions_read_no_names(
        self,
        task: "Task",
        django_assert_num_queries: Any,  # pytest-django fixture, untyped
    ) -> None:
        workspace_id = _workspace_id(task)
        add_comment.execute(
            workspace_id, task.id, "plain", actor=Actor.person(UserFactory.create().pk)
        )

        # The task, then its entries: no agent or member is read.
        with django_assert_num_queries(2):
            [entry] = list_activity.execute(workspace_id, task.id)

        assert entry.payload == {}


def _working(task: "Task", auth: "AuthContext | None" = None) -> Actor:
    """An agent of the task's board set working, through `auth` when given."""
    coder = Actor.agent(AgentFactory.create(board=task.column.board).pk)
    assign_task.execute(_workspace_id(task), task.id, coder, actor=coder)
    if auth is None:
        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)
        return coder
    with request_credential.bound(auth):
        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)
    return coder


def _status_entry(task: "Task") -> ActivityEntry:
    entries = list_activity.execute(_workspace_id(task), task.id)
    return next(e for e in entries if e.kind is ActivityKind.STATUS_CHANGED)


@pytest.mark.integration
@pytest.mark.django_db
class TestStatusVia:
    """K240.2: a status entry names whose connection it came through."""

    def test_an_oauth_connection_names_its_person(self, task: "Task") -> None:
        rita = UserFactory.create(first_name="Rita", last_name="Moraes")
        _working(task, oauth_auth(_workspace_id(task), rita.pk))

        assert _status_entry(task).via == StatusVia(ViaKind.PERSON, "Rita Moraes")

    def test_a_workspace_token_names_its_label(self, task: "Task") -> None:
        _working(task, token_auth(_workspace_id(task), "Claude desktop"))

        assert _status_entry(task).via == StatusVia(ViaKind.TOKEN, "Claude desktop")

    def test_an_agent_token_names_nobody(self, task: "Task") -> None:
        coder = Actor.agent(AgentFactory.create(board=task.column.board).pk)
        assign_task.execute(_workspace_id(task), task.id, coder, actor=coder)
        with request_credential.bound(
            AuthContext.for_agent_token(_workspace_id(task), 41, coder.id)
        ):
            set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        assert _status_entry(task).via is None

    def test_a_connection_of_another_workspace_is_never_named(self, task: "Task") -> None:
        # The entry still records the credential the call came through
        # (K31.1), but the timeline never names another workspace's person.
        stranger = UserFactory.create(first_name="Eve", last_name="Outsider")
        _working(task, oauth_auth(WorkspaceFactory.create().pk, stranger.pk))

        entry = _status_entry(task)

        assert entry.payload["credential"]["kind"] == "oauth"
        assert entry.via is None

    def test_other_entries_name_nobody(self, task: "Task") -> None:
        coder = _working(task, oauth_auth(_workspace_id(task)))
        with request_credential.bound(oauth_auth(_workspace_id(task))):
            add_comment.execute(_workspace_id(task), task.id, "Started", actor=coder)

        entries = list_activity.execute(_workspace_id(task), task.id)

        assert [e.via is None for e in entries] == [True, False, True]

    def test_reads_every_connection_in_one_query(
        self,
        task: "Task",
        django_assert_num_queries: Any,  # pytest-django fixture, untyped
    ) -> None:
        for _ in range(3):
            _working(task, oauth_auth(_workspace_id(task)))

        # The task, its entries, then every connection with its person at once.
        with django_assert_num_queries(3):
            entries = list_activity.execute(_workspace_id(task), task.id)

        assert sum(entry.via is not None for entry in entries) == 3
