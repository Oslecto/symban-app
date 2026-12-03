import pytest

from apps.agents._archive_helpers import World
from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import (
    ActingAgentOnAnotherBoard,
    AgentCannotArchiveItself,
    AgentManagesWorkspaceWebhook,
    AgentNotFound,
)
from apps.agents.factories import AgentFactory
from apps.agents.models import Agent, ProcessedEvent
from apps.agents.usecases import archive_agent, unarchive_agent
from apps.boards.factories import BoardFactory
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.dispatches.models import WebhookDelivery
from apps.tasks.models import Activity, ApprovalRequest, TaskAssignee


@pytest.fixture
def world(db: None) -> World:
    return World()


def _archived(agent_id: int) -> bool:
    return Agent.objects.get(pk=agent_id).archived_at is not None


def _assigned_tasks(agent_id: int) -> set[int]:
    return set(TaskAssignee.objects.filter(agent_id=agent_id).values_list("task_id", flat=True))


def _entries(task_id: int, kind: str) -> list[tuple[str, int | None, dict[str, object]]]:
    rows = Activity.objects.filter(task_id=task_id, kind=kind).order_by("pk")
    return [(r.actor_kind, r.actor_person_id or r.actor_agent_id, r.payload) for r in rows]


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveAgent:
    def test_a_person_archives_and_the_agent_leaves_its_open_tasks(self, world: World) -> None:
        result = archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        assert _archived(world.coder.pk)
        assert (result.changed, result.unassigned_task_ids) == (
            True,
            tuple(sorted((world.open_task.pk, world.asked_task.pk))),
        )
        # Done and archived tasks keep it, as a record.
        assert _assigned_tasks(world.coder.pk) == {world.done_task.pk, world.archived_task.pk}
        assert _entries(world.open_task.pk, "unassigned") == [
            (
                "person",
                world.person.id,
                {"assignee": {"kind": "agent", "id": world.coder.pk, "name": "Coder"}},
            )
        ]

    def test_its_open_requests_are_withdrawn_with_a_timeline_entry(self, world: World) -> None:
        result = archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        states = dict(ApprovalRequest.objects.values_list("pk", "state"))
        assert states == {world.request.pk: "withdrawn", world.ceo_request.pk: "open"}
        assert result.withdrawn_request_ids == (world.request.pk,)
        assert _entries(world.asked_task.pk, "approval_withdrawn") == [
            (
                "person",
                world.person.id,
                {
                    "request_id": world.request.pk,
                    "question": "Ship?",
                    "agent": {"id": world.coder.pk, "name": "Coder"},
                },
            )
        ]

    def test_an_agent_of_the_board_archives_a_peer(self, world: World) -> None:
        archive_agent.execute(
            world.workspace_id,
            world.coder.pk,
            actor=Actor.agent(world.ceo.pk),
            event=agent_event(world.ceo.pk, "a1"),
        )

        assert _archived(world.coder.pk)
        [(kind, actor_id, _)] = _entries(world.open_task.pk, "unassigned")
        assert (kind, actor_id) == ("agent", world.ceo.pk)

    def test_an_agent_cannot_archive_itself(self, world: World) -> None:
        with pytest.raises(AgentCannotArchiveItself):
            archive_agent.execute(
                world.workspace_id,
                world.coder.pk,
                actor=Actor.agent(world.coder.pk),
                event=agent_event(world.coder.pk, "a1"),
            )

        assert not _archived(world.coder.pk)
        assert not ProcessedEvent.objects.filter(agent_id=world.coder.pk, event_id="a1").exists()

    def test_an_agent_of_another_board_is_refused(self, world: World) -> None:
        outsider = AgentFactory.create(board=BoardFactory.create(workspace=world.board.workspace))

        with pytest.raises(ActingAgentOnAnotherBoard):
            archive_agent.execute(
                world.workspace_id, world.coder.pk, actor=Actor.agent(outsider.pk)
            )

        assert not _archived(world.coder.pk)

    def test_the_workspace_webhook_manager_cannot_be_archived(self, world: World) -> None:
        WorkspaceWebhookFactory.create(workspace=world.board.workspace, manager_agent=world.coder)

        with pytest.raises(AgentManagesWorkspaceWebhook):
            archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        assert not _archived(world.coder.pk)
        assert world.open_task.pk in _assigned_tasks(world.coder.pk)
        assert ApprovalRequest.objects.get(pk=world.request.pk).state == "open"

    def test_an_agent_of_another_workspace_is_not_found(self, world: World) -> None:
        foreign = AgentFactory.create()

        with pytest.raises(AgentNotFound):
            archive_agent.execute(world.workspace_id, foreign.pk, actor=world.person)

        assert not _archived(foreign.pk)

    def test_idempotent_archiving_an_archived_agent_changes_nothing(self, world: World) -> None:
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
        entries = Activity.objects.count()

        again = archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        assert (again.changed, again.unassigned_task_ids, again.withdrawn_request_ids) == (
            False,
            (),
            (),
        )
        assert Activity.objects.count() == entries

    def test_replay_with_the_same_event_id_answers_the_first_result(self, world: World) -> None:
        event = agent_event(world.ceo.pk, "a1")
        actor = Actor.agent(world.ceo.pk)
        first = archive_agent.execute(world.workspace_id, world.coder.pk, actor=actor, event=event)
        unarchive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
        entries = Activity.objects.count()

        again = archive_agent.execute(world.workspace_id, world.coder.pk, actor=actor, event=event)

        assert (again.changed, again.unassigned_task_ids, again.withdrawn_request_ids) == (
            first.changed,
            first.unassigned_task_ids,
            first.withdrawn_request_ids,
        )
        # The replay archived nothing again: the restore stands.
        assert not _archived(world.coder.pk)
        assert Activity.objects.count() == entries


@pytest.mark.integration
@pytest.mark.django_db
class TestUnarchiveAgent:
    def test_restore_brings_it_back_without_reassigning_or_reopening(self, world: World) -> None:
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        result = unarchive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        assert (result.changed, _archived(world.coder.pk)) == (True, False)
        assert _assigned_tasks(world.coder.pk) == {world.done_task.pk, world.archived_task.pk}
        assert ApprovalRequest.objects.get(pk=world.request.pk).state == "withdrawn"

    def test_an_agent_of_another_workspace_is_not_found(self, world: World) -> None:
        foreign = AgentFactory.create()

        with pytest.raises(AgentNotFound):
            unarchive_agent.execute(world.workspace_id, foreign.pk, actor=world.person)

    def test_idempotent_restoring_an_active_agent_changes_nothing(self, world: World) -> None:
        result = unarchive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        assert (result.changed, _archived(world.coder.pk)) == (False, False)

    def test_an_agent_of_another_board_is_refused(self, world: World) -> None:
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
        outsider = AgentFactory.create(board=BoardFactory.create(workspace=world.board.workspace))

        with pytest.raises(ActingAgentOnAnotherBoard):
            unarchive_agent.execute(
                world.workspace_id, world.coder.pk, actor=Actor.agent(outsider.pk)
            )

        assert _archived(world.coder.pk)

    def test_replay_with_the_same_event_id_restores_once(self, world: World) -> None:
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
        event = agent_event(world.ceo.pk, "u1")
        actor = Actor.agent(world.ceo.pk)
        first = unarchive_agent.execute(
            world.workspace_id, world.coder.pk, actor=actor, event=event
        )
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        again = unarchive_agent.execute(
            world.workspace_id, world.coder.pk, actor=actor, event=event
        )

        assert (first.changed, again.changed) == (True, True)
        assert _archived(world.coder.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestPublishes:
    @pytest.fixture
    def manager(self, world: World) -> Agent:
        manager = AgentFactory.create(board=world.board, name="Manager")
        WorkspaceWebhookFactory.create(
            workspace=world.board.workspace, manager_agent=manager, enabled=True
        )
        return manager

    def _changes(self) -> list[tuple[str, object, object]]:
        rows = WebhookDelivery.objects.filter(event__startswith="agent.").order_by("pk")
        return [
            (r.event, r.payload["change"]["revision"], r.payload["change"]["details"]) for r in rows
        ]

    def test_archive_and_restore_publish_one_event_each(self, world: World, manager: Agent) -> None:
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
        unarchive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
        unarchive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        assert self._changes() == [
            ("agent.archived", 1, {"unassigned_tasks": 2, "withdrawn_approvals": 1}),
            ("agent.unarchived", 2, {}),
        ]
        unassigned = WebhookDelivery.objects.filter(event="task.unassigned").count()
        assert unassigned == 2
