from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.integrations.factories import IntegrationFactory
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.column_times import ColumnEvent
from apps.tasks.domain.work_reports import Entry
from apps.tasks.factories import TaskAssigneeFactory, TaskFactory
from apps.tasks.gateways import activity_gateway
from apps.tasks.models import Activity, Task
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory
from core import request_credential


@pytest.mark.integration
@pytest.mark.django_db
class TestRecord:
    def test_stores_a_persons_entry(self) -> None:
        task, person = TaskFactory.create(), UserFactory.create()

        activity_gateway.record(
            task.id, ActivityKind.COMMENT, Actor.person(person.id), text="Looks good"
        )

        row = Activity.objects.get(task=task)
        assert (row.kind, row.actor_kind, row.actor_person_id, row.actor_agent_id) == (
            "comment",
            "person",
            person.id,
            None,
        )
        assert (row.text, row.payload) == ("Looks good", {})

    def test_stores_an_agents_entry_with_its_payload(self) -> None:
        task, agent = TaskFactory.create(), AgentFactory.create()

        activity_gateway.record(
            task.id,
            ActivityKind.MOVED,
            Actor.agent(agent.id),
            payload={"to_column": {"id": 2, "name": "Done"}},
        )

        row = Activity.objects.get(task=task)
        assert (row.kind, row.actor_kind, row.actor_person_id, row.actor_agent_id) == (
            "moved",
            "agent",
            None,
            agent.id,
        )
        assert row.payload == {"to_column": {"id": 2, "name": "Done"}}

    def test_no_actor_is_the_system(self) -> None:
        task = TaskFactory.create()

        activity_gateway.record(task.id, ActivityKind.STATUS_CHANGED, None, text="HTTP 500")

        row = Activity.objects.get(task=task)
        assert (row.actor_kind, row.actor_person_id, row.actor_agent_id, row.text) == (
            "system",
            None,
            None,
            "HTTP 500",
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestRecordAnIntegration:
    """K134.2: an integration is its own author, through its own FK."""

    def test_stores_an_integrations_entry(self) -> None:
        task, integration = TaskFactory.create(), IntegrationFactory.create()

        activity_gateway.record(task.id, ActivityKind.CREATED, Actor.integration(integration.pk))

        row = Activity.objects.get(task=task)
        assert (
            row.actor_kind,
            row.actor_integration_id,
            row.actor_person_id,
            row.actor_agent_id,
        ) == ("integration", integration.pk, None, None)

    def test_loads_the_integration_with_the_entry(self) -> None:
        task, integration = TaskFactory.create(), IntegrationFactory.create(name="Sentry")
        row = activity_gateway.record(
            task.id, ActivityKind.CREATED, Actor.integration(integration.pk)
        )

        with CaptureQueriesContext(connection) as queries:
            loaded = [activity_gateway.get(row.pk), activity_gateway.list_newest(task.id, 5)[0]]
            names = [entry.actor_integration and entry.actor_integration.name for entry in loaded]

        assert (names, len(queries)) == (["Sentry", "Sentry"], 2)

    def test_leaves_out_only_what_the_integration_wrote(self) -> None:
        task, integration = TaskFactory.create(), IntegrationFactory.create()
        # A person whose id is the integration's: excluding one is not the other.
        person = UserFactory.create(id=integration.pk)
        written = [
            activity_gateway.record(task.id, ActivityKind.COMMENT, actor).pk
            for actor in [None, Actor.integration(integration.pk), Actor.person(person.id)]
        ]

        rows = activity_gateway.list_after(
            task.column.board_id, written[0], 10, exclude=Actor.integration(integration.pk)
        )

        assert [row.pk for row in rows] == [written[2]]


@pytest.mark.integration
@pytest.mark.django_db
class TestRecordProvenance:
    """K31.1: an entry written during an MCP call names the credential used."""

    def test_an_agents_entry_inside_an_mcp_call_names_the_credential(self) -> None:
        task, agent = TaskFactory.create(), AgentFactory.create()
        auth = AuthContext.for_agent_token(agent.workspace_id, 41, agent.id)

        with request_credential.bound(auth):
            activity_gateway.record(
                task.id, ActivityKind.COMMENT, Actor.agent(agent.id), payload={"k": 1}
            )

        assert Activity.objects.get(task=task).payload == {
            "k": 1,
            "source": "mcp",
            "credential": {"kind": "agent_token", "id": 41},
        }

    def test_a_system_entry_inside_an_mcp_call_has_none(self) -> None:
        task, agent = TaskFactory.create(), AgentFactory.create()
        auth = AuthContext.for_agent_token(agent.workspace_id, 41, agent.id)

        with request_credential.bound(auth):
            activity_gateway.record(task.id, ActivityKind.STATUS_CHANGED, None)

        assert Activity.objects.get(task=task).payload == {}

    def test_an_entry_outside_an_mcp_call_has_none(self) -> None:
        task, agent = TaskFactory.create(), AgentFactory.create()
        auth = AuthContext.for_agent_token(agent.workspace_id, 41, agent.id)
        with request_credential.bound(auth):
            pass

        activity_gateway.record(task.id, ActivityKind.COMMENT, Actor.agent(agent.id))

        assert Activity.objects.get(task=task).payload == {}


@pytest.mark.integration
@pytest.mark.django_db
class TestListAfter:
    def test_lists_the_boards_entries_after_an_id_in_id_order_up_to_the_limit(self) -> None:
        task = TaskFactory.create()
        neighbour = TaskFactory.create(column__board=task.column.board)
        elsewhere = TaskFactory.create()
        written = [
            activity_gateway.record(t.id, ActivityKind.COMMENT, None, text=str(n)).pk
            for n, t in enumerate([task, elsewhere, neighbour, task, task])
        ]

        rows = activity_gateway.list_after(task.column.board_id, written[0], 2)

        assert [row.pk for row in rows] == [written[2], written[3]]
        assert rows[0].task.column.board_id == task.column.board_id

    def test_leaves_out_what_the_excluded_actor_wrote(self) -> None:
        task, agent = TaskFactory.create(), AgentFactory.create()
        person = UserFactory.create()
        written = [
            activity_gateway.record(task.id, ActivityKind.COMMENT, actor).pk
            for actor in [None, Actor.person(person.id), Actor.agent(agent.id), None]
        ]

        rows = activity_gateway.list_after(
            task.column.board_id, written[0], 10, exclude=Actor.person(person.id)
        )

        assert [row.pk for row in rows] == [written[2], written[3]]


@pytest.mark.integration
@pytest.mark.django_db
class TestListForAgent:
    def test_lists_what_others_wrote_that_concerns_the_agent_in_id_order(self) -> None:
        mine = TaskFactory.create()
        other_task = TaskFactory.create(column=mine.column)
        agent, other = AgentFactory.create(), AgentFactory.create()
        TaskAssigneeFactory.create(task=mine, agent=agent)
        person = Actor.person(UserFactory.create().id)
        me = {"id": agent.id, "name": agent.name}

        def write(task_id: int, kind: ActivityKind, actor: Actor, **payload: object) -> int:
            return activity_gateway.record(task_id, kind, actor, payload=payload).id

        answered = write(mine.id, ActivityKind.APPROVED, person, request_id=1, agent=me)
        replied = write(other_task.id, ActivityKind.REPLIED, person, request_id=2, agent=me)
        write(mine.id, ActivityKind.APPROVED, person, request_id=3, agent={"id": other.id})
        commented = write(mine.id, ActivityKind.COMMENT, Actor.agent(other.id))
        write(mine.id, ActivityKind.COMMENT, Actor.agent(agent.id))
        write(other_task.id, ActivityKind.COMMENT, person)
        assignee = {"kind": "agent", "id": agent.id, "name": agent.name}
        assigned = write(other_task.id, ActivityKind.ASSIGNED, person, assignee=assignee)
        write(mine.id, ActivityKind.ASSIGNED, person, assignee={**assignee, "kind": "person"})
        write(mine.id, ActivityKind.MOVED, person)
        workspace_id = mine.board.workspace_id

        rows = activity_gateway.list_for_agent(workspace_id, agent.id, 0, 10)

        assert [row.pk for row in rows] == [answered, replied, commented, assigned]
        assert activity_gateway.list_for_agent(workspace_id, agent.id, answered, 2) == rows[1:3]
        assert activity_gateway.list_for_agent(workspace_id + 1, agent.id, 0, 10) == []

    def test_lists_mentions_of_the_agent_on_any_task(self) -> None:
        task = TaskFactory.create()
        agent, other = AgentFactory.create(), AgentFactory.create()
        person = Actor.person(UserFactory.create().id)
        me, them = {"kind": "agent", "id": agent.id}, {"kind": "agent", "id": other.id}
        as_person = {"kind": "person", "id": agent.id}

        def write(kind: ActivityKind, actor: Actor, **payload: object) -> int:
            return activity_gateway.record(task.id, kind, actor, payload=payload).id

        created = write(ActivityKind.CREATED, person, mentions_added=[me])
        commented = write(ActivityKind.COMMENT, person, mentions=[them, me])
        edited = write(ActivityKind.EDITED, Actor.agent(other.id), mentions_added=[me])
        write(ActivityKind.COMMENT, person, mentions=[them, as_person])
        write(ActivityKind.EDITED, person, mentions_added=[them])
        write(ActivityKind.COMMENT, Actor.agent(agent.id), mentions=[me])

        rows = activity_gateway.list_for_agent(task.board.workspace_id, agent.id, 0, 10)

        assert [row.pk for row in rows] == [created, commented, edited]

    def test_mentions_load_in_one_query_however_many(self) -> None:
        agent = AgentFactory.create()
        mention = {"mentions": [{"kind": "agent", "id": agent.id}]}
        person = Actor.person(UserFactory.create().id)
        first = TaskFactory.create()
        tasks = [first, *TaskFactory.create_batch(2, column=first.column)]
        for task in tasks:
            activity_gateway.record(task.id, ActivityKind.COMMENT, person, payload=mention)

        with CaptureQueriesContext(connection) as queries:
            rows = activity_gateway.list_for_agent(first.board.workspace_id, agent.id, 0, 10)
            loaded = [
                (row.task.column.name, row.actor_person and row.actor_person.pk) for row in rows
            ]

        assert len(queries) == 1
        assert loaded == [(task.column.name, person.id) for task in tasks]

    def test_loads_the_task_column_and_author_in_one_query(self) -> None:
        task, agent = TaskFactory.create(), AgentFactory.create()
        TaskAssigneeFactory.create(task=task, agent=agent)
        author = AgentFactory.create()
        activity_gateway.record(task.id, ActivityKind.COMMENT, Actor.agent(author.id))

        with CaptureQueriesContext(connection) as queries:
            (row,) = activity_gateway.list_for_agent(task.board.workspace_id, agent.id, 0, 10)
            loaded = (row.task.column.name, row.actor_agent and row.actor_agent.name)

        assert len(queries) == 1
        assert loaded == (task.column.name, author.name)


def _write(task_id: int, kind: ActivityKind, actor: Actor, **payload: object) -> int:
    return activity_gateway.record(task_id, kind, actor, payload=payload).id


@pytest.mark.integration
@pytest.mark.django_db
class TestMentionsOfPerson:
    def test_reads_others_mentions_of_the_person_newest_first(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.board.workspace_id
        me, them = UserFactory.create().id, UserFactory.create().id
        mine, theirs = {"kind": "person", "id": me}, {"kind": "person", "id": them}
        as_agent = {"kind": "agent", "id": me}
        by_them = Actor.person(them)
        created = _write(task.id, ActivityKind.CREATED, by_them, mentions_added=[mine])
        commented = _write(task.id, ActivityKind.COMMENT, by_them, mentions=[theirs, mine])
        _write(task.id, ActivityKind.COMMENT, by_them, mentions=[theirs, as_agent])
        _write(task.id, ActivityKind.COMMENT, Actor.person(me), mentions=[mine])

        rows = activity_gateway.list_mentioning_person(workspace_id, me, 10, within=None)

        assert [row.pk for row in rows] == [commented, created]
        assert activity_gateway.list_mentioning_person(workspace_id, me, 1, within=None) == rows[:1]
        assert activity_gateway.list_mentioning_person(workspace_id + 1, me, 10, within=None) == []
        assert (
            activity_gateway.count_mentioning_person(workspace_id, me, after_id=0, within=None) == 2
        )
        assert (
            activity_gateway.count_mentioning_person(
                workspace_id, me, after_id=created, within=None
            )
            == 1
        )

    def test_newest_at_most_an_id(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.board.workspace_id
        me, them = UserFactory.create().id, Actor.person(UserFactory.create().id)
        mine = {"kind": "person", "id": me}
        older = _write(task.id, ActivityKind.COMMENT, them, mentions=[mine])
        newer = _write(task.id, ActivityKind.COMMENT, them, mentions=[mine])

        newest = [
            activity_gateway.newest_mentioning_person(workspace_id, me, at_most=at_most)
            for at_most in (newer + 5, newer - 1, older - 1)
        ]

        assert newest == [newer, older, None]

    def test_loads_the_task_and_author_in_one_query(self) -> None:
        me, author = UserFactory.create().id, AgentFactory.create()
        mention = {"mentions": [{"kind": "person", "id": me}]}
        first = TaskFactory.create()
        tasks = [first, *TaskFactory.create_batch(2, column=first.column)]
        # A person too: their photo (K219.4) is on the membership.
        person = MembershipFactory.create(workspace=first.board.workspace).user
        for task in tasks:
            activity_gateway.record(
                task.id, ActivityKind.COMMENT, Actor.agent(author.id), payload=mention
            )
        activity_gateway.record(
            first.id, ActivityKind.COMMENT, Actor.person(person.pk), payload=mention
        )

        with CaptureQueriesContext(connection) as queries:
            rows = activity_gateway.list_mentioning_person(
                first.board.workspace_id, me, 10, within=None
            )
            loaded = [
                (
                    row.task.key,
                    row.actor_agent.name
                    if row.actor_agent
                    else row.actor_person and row.actor_person.membership.pk,
                )
                for row in rows
            ]

        assert len(queries) == 1
        assert loaded == [
            (first.key, person.membership.pk),
            *[(task.key, author.name) for task in reversed(tasks)],
        ]


@pytest.mark.integration
@pytest.mark.django_db
class TestNewestIdUntil:
    def test_is_the_newest_entry_of_the_workspace_written_by_then(self) -> None:
        task = TaskFactory.create()
        first = activity_gateway.record(task.id, ActivityKind.COMMENT, None)
        elsewhere = activity_gateway.record(TaskFactory.create().id, ActivityKind.COMMENT, None)
        workspace_id = task.board.workspace_id

        assert activity_gateway.newest_id_until(workspace_id, elsewhere.created_at) == first.pk
        assert activity_gateway.newest_id_until(workspace_id, first.created_at - timedelta(1)) == 0


@pytest.mark.integration
@pytest.mark.django_db
class TestLastAgentActivityAt:
    def test_is_the_newest_agent_entry_of_the_board(self) -> None:
        task = TaskFactory.create()
        agent = AgentFactory.create(workspace=task.column.board.workspace)
        entry = activity_gateway.record(task.id, ActivityKind.COMMENT, Actor.agent(agent.id))
        activity_gateway.record(
            task.id, ActivityKind.COMMENT, Actor.person(UserFactory.create().id)
        )
        elsewhere = TaskFactory.create()
        activity_gateway.record(elsewhere.id, ActivityKind.COMMENT, Actor.agent(agent.id))

        assert activity_gateway.last_agent_activity_at(task.column.board_id) == entry.created_at

    def test_is_none_when_no_agent_ever_wrote(self) -> None:
        task = TaskFactory.create()
        activity_gateway.record(
            task.id, ActivityKind.COMMENT, Actor.person(UserFactory.create().id)
        )

        assert activity_gateway.last_agent_activity_at(task.column.board_id) is None


@pytest.mark.integration
@pytest.mark.django_db
class TestFirstAgentEntry:
    def test_is_the_oldest_agent_entry_of_the_workspace_with_its_task(self) -> None:
        task = TaskFactory.create()
        workspace = task.column.board.workspace
        agent = AgentFactory.create(workspace=workspace)
        activity_gateway.record(
            task.id, ActivityKind.COMMENT, Actor.person(UserFactory.create().id)
        )
        first = activity_gateway.record(task.id, ActivityKind.COMMENT, Actor.agent(agent.id))
        other_board = TaskFactory.create(board__workspace=workspace)
        activity_gateway.record(other_board.id, ActivityKind.COMMENT, Actor.agent(agent.id))

        with CaptureQueriesContext(connection) as queries:
            entry = activity_gateway.first_agent_entry(workspace.id)
            assert entry is not None
            assert (entry.pk, entry.task.key, entry.task.board_id) == (
                first.pk,
                task.key,
                task.board_id,
            )
        assert len(queries) == 1

    def test_is_none_when_no_agent_wrote_in_the_workspace(self) -> None:
        task = TaskFactory.create()
        activity_gateway.record(
            task.id, ActivityKind.COMMENT, Actor.person(UserFactory.create().id)
        )
        elsewhere = TaskFactory.create()
        agent = AgentFactory.create(workspace=elsewhere.column.board.workspace)
        activity_gateway.record(elsewhere.id, ActivityKind.COMMENT, Actor.agent(agent.id))

        assert activity_gateway.first_agent_entry(task.column.board.workspace_id) is None

    def test_on_a_board_is_the_oldest_agent_entry_of_that_board(self) -> None:
        older = TaskFactory.create()
        workspace = older.column.board.workspace
        agent = AgentFactory.create(workspace=workspace)
        activity_gateway.record(older.id, ActivityKind.COMMENT, Actor.agent(agent.id))
        task = TaskFactory.create(column__board__workspace=workspace)
        first = activity_gateway.record(task.id, ActivityKind.COMMENT, Actor.agent(agent.id))
        activity_gateway.record(task.id, ActivityKind.COMMENT, Actor.agent(agent.id))

        entry = activity_gateway.first_agent_entry(workspace.id, board_id=task.board_id)

        assert entry is not None
        assert (entry.pk, entry.task.title) == (first.pk, task.title)

    def test_on_a_board_of_another_workspace_is_none(self) -> None:
        task = TaskFactory.create()
        agent = AgentFactory.create(workspace=task.column.board.workspace)
        activity_gateway.record(task.id, ActivityKind.COMMENT, Actor.agent(agent.id))
        other = WorkspaceFactory.create()

        assert activity_gateway.first_agent_entry(other.id, board_id=task.board_id) is None


def _elsewhere(task: Task) -> Task:
    """A task on another board of the task's workspace."""
    return TaskFactory.create(column=ColumnFactory.create(board__workspace=task.board.workspace))


@pytest.mark.integration
@pytest.mark.django_db
class TestListForAgents:
    def test_lists_every_entry_that_concerns_some_agent_in_id_order(self) -> None:
        task = TaskFactory.create()
        unassigned = TaskFactory.create(column=task.column)
        agent = AgentFactory.create()
        TaskAssigneeFactory.create(task=task, agent=agent)
        TaskAssigneeFactory.create(task=unassigned, person=UserFactory.create())
        person = Actor.person(UserFactory.create().id)
        to_agent = {"kind": "agent", "id": agent.id}
        to_person = {"kind": "person", "id": person.id}

        answered = _write(task.id, ActivityKind.REPLIED, person, request_id=1, agent=to_agent)
        commented = _write(task.id, ActivityKind.COMMENT, Actor.agent(agent.id))
        _write(unassigned.id, ActivityKind.COMMENT, person)
        assigned = _write(unassigned.id, ActivityKind.ASSIGNED, person, assignee=to_agent)
        _write(unassigned.id, ActivityKind.ASSIGNED, person, assignee=to_person)
        mentioned = _write(unassigned.id, ActivityKind.COMMENT, person, mentions=[to_agent])
        added = _write(unassigned.id, ActivityKind.EDITED, person, mentions_added=[to_agent])
        _write(unassigned.id, ActivityKind.COMMENT, person, mentions=[to_person])
        _write(task.id, ActivityKind.MOVED, person)

        rows = activity_gateway.list_for_agents(task.board_id, 0, 10)

        assert [row.pk for row in rows] == [answered, commented, assigned, mentioned, added]
        assert activity_gateway.list_for_agents(task.board_id, answered, 2) == rows[1:3]

    def test_reads_one_board_only(self) -> None:
        task = TaskFactory.create()
        elsewhere = _elsewhere(task)
        person = Actor.person(UserFactory.create().id)
        mention = [{"kind": "agent", "id": AgentFactory.create().id}]
        here = _write(task.id, ActivityKind.COMMENT, person, mentions=mention)
        there = _write(elsewhere.id, ActivityKind.COMMENT, person, mentions=mention)

        rows = activity_gateway.list_for_agents(task.board_id, 0, 10)

        assert [row.pk for row in rows] == [here]
        assert [row.pk for row in activity_gateway.list_for_agents(elsewhere.board_id, 0, 10)] == [
            there
        ]

    def test_loads_the_task_column_and_author_in_one_query(self) -> None:
        task, author = TaskFactory.create(), AgentFactory.create()
        TaskAssigneeFactory.create(task=task, agent=AgentFactory.create())
        activity_gateway.record(task.id, ActivityKind.COMMENT, Actor.agent(author.id))

        with CaptureQueriesContext(connection) as queries:
            (row,) = activity_gateway.list_for_agents(task.board_id, 0, 10)
            loaded = (row.task.column.name, row.actor_agent and row.actor_agent.name)

        assert len(queries) == 1
        assert loaded == (task.column.name, author.name)


@pytest.mark.integration
@pytest.mark.django_db
class TestListForAgentOnBoard:
    def test_a_board_narrows_one_agents_inbox(self) -> None:
        task = TaskFactory.create()
        person = Actor.person(UserFactory.create().id)
        agent = AgentFactory.create()
        mention = [{"kind": "agent", "id": agent.id}]
        here = _write(task.id, ActivityKind.COMMENT, person, mentions=mention)
        _write(_elsewhere(task).id, ActivityKind.COMMENT, person, mentions=mention)
        workspace_id = task.board.workspace_id

        rows = activity_gateway.list_for_agent(workspace_id, agent.id, 0, 10, task.board_id)

        assert [row.pk for row in rows] == [here]
        assert len(activity_gateway.list_for_agent(workspace_id, agent.id, 0, 10)) == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestReportEntries:
    def test_the_boards_entries_since_a_moment_oldest_first(self) -> None:
        task = TaskFactory.create()
        person = UserFactory.create()
        old = activity_gateway.record(task.pk, ActivityKind.COMMENT, Actor.person(person.pk))
        Activity.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=9))
        created = activity_gateway.record(
            task.pk,
            ActivityKind.CREATED,
            Actor.person(person.pk),
            payload={"column": {"id": 5, "name": "To do"}},
        )
        moved = activity_gateway.record(
            task.pk,
            ActivityKind.MOVED,
            None,
            payload={
                "from_column": {"id": 5, "name": "To do"},
                "to_column": {"id": 6, "name": "Done"},
            },
        )
        # An archived entry names a column too, but it is not where a card went.
        activity_gateway.record(
            task.pk, ActivityKind.ARCHIVED, None, payload={"column": {"id": 6, "name": "Done"}}
        )
        TaskFactory.create()  # another board's card

        entries = activity_gateway.report_entries_since(
            [task.board_id], timezone.now() - timedelta(days=1)
        )

        assert [(e.kind, e.column_id, e.actor_kind, e.person_id) for e in entries] == [
            ("created", 5, "person", person.pk),
            ("moved", 6, "system", None),
            ("archived", None, "system", None),
        ]
        assert entries[0] == Entry(
            task_id=task.pk,
            board_id=task.board_id,
            kind="created",
            at=created.created_at,
            actor_kind="person",
            person_id=person.pk,
            credential_kind=None,
            credential_id=None,
            column_id=5,
        )
        assert entries[1].at == moved.created_at

    def test_names_the_credential_an_agent_acted_through(self) -> None:
        task, agent = TaskFactory.create(), AgentFactory.create()
        auth = AuthContext.for_oauth(agent.workspace_id, 41, person_id=None)
        with request_credential.bound(auth):
            activity_gateway.record(task.pk, ActivityKind.COMMENT, Actor.agent(agent.pk))

        (entry,) = activity_gateway.report_entries_since([task.board_id], task.created_at)

        assert (entry.credential_kind, entry.credential_id) == ("oauth", 41)

    def test_the_cards_entries_before_a_moment(self) -> None:
        task, other = TaskFactory.create(), TaskFactory.create()
        for card in (task, other):
            row = activity_gateway.record(card.pk, ActivityKind.COMMENT, None)
            Activity.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(days=9))
        activity_gateway.record(task.pk, ActivityKind.COMMENT, None)

        entries = activity_gateway.report_entries_before(
            [task.pk], timezone.now() - timedelta(days=1)
        )

        assert [(e.task_id, e.kind) for e in entries] == [(task.pk, "comment")]


def _at(row: Activity, days_ago: float) -> Activity:
    Activity.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(days=days_ago))
    row.refresh_from_db()
    return row


def _column(column_id: int) -> dict[str, object]:
    return {"id": column_id, "name": f"C{column_id}"}


@pytest.mark.integration
@pytest.mark.django_db
class TestColumnEvents:
    """K407: the column events the time in each column is rebuilt from."""

    def test_the_boards_column_events_since_a_moment_oldest_first(self) -> None:
        task = TaskFactory.create()
        record = activity_gateway.record
        _at(record(task.pk, ActivityKind.CREATED, None, payload={"column": _column(5)}), 9)
        moved = record(
            task.pk,
            ActivityKind.MOVED,
            None,
            payload={"from_column": _column(5), "to_column": _column(6)},
        )
        record(task.pk, ActivityKind.COMMENT, None, text="not a column event")
        record(task.pk, ActivityKind.ARCHIVED, None, payload={"column": _column(6)})
        record(task.pk, ActivityKind.UNARCHIVED, None, payload={"column": _column(6)})
        other = TaskFactory.create()
        record(other.pk, ActivityKind.CREATED, None, payload={"column": _column(9)})

        events = activity_gateway.column_events_since(
            [task.board_id], timezone.now() - timedelta(days=1)
        )

        assert [(e.kind, e.column_id, e.from_column_id) for e in events] == [
            ("moved", 6, 5),
            ("archived", 6, None),
            ("unarchived", 6, None),
        ]
        assert events[0] == ColumnEvent(
            task_id=task.pk,
            board_id=task.board_id,
            task_key=task.key,
            kind="moved",
            at=moved.created_at,
            column_id=6,
            from_column_id=5,
        )

    def test_each_cards_last_column_event_before_a_moment(self) -> None:
        task = TaskFactory.create()
        board = task.board_id
        quiet = TaskFactory.create(column=task.column)
        record = activity_gateway.record
        _at(record(task.pk, ActivityKind.CREATED, None, payload={"column": _column(5)}), 9)
        last = _at(
            record(
                task.pk,
                ActivityKind.MOVED,
                None,
                payload={"from_column": _column(5), "to_column": _column(6)},
            ),
            8,
        )
        _at(record(task.pk, ActivityKind.COMMENT, None, text="later, not a column event"), 7)
        record(task.pk, ActivityKind.ARCHIVED, None, payload={"column": _column(6)})
        _at(record(quiet.pk, ActivityKind.CREATED, None, payload={"column": _column(5)}), 30)
        TaskFactory.create()  # another board's card

        events = activity_gateway.last_column_events_before(
            [board], timezone.now() - timedelta(days=1)
        )

        assert sorted((e.task_id, e.kind, e.column_id) for e in events) == sorted(
            [(task.pk, "moved", 6), (quiet.pk, "created", 5)]
        )
        assert next(e.at for e in events if e.task_id == task.pk) == last.created_at

    def test_one_query_each(self) -> None:
        task = TaskFactory.create()
        since = timezone.now() - timedelta(days=1)
        with CaptureQueriesContext(connection) as queries:
            activity_gateway.column_events_since([task.board_id], since)
            activity_gateway.last_column_events_before([task.board_id], since)

        assert len(queries) == 2
