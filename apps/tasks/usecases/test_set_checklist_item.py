import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.agents.models import ProcessedEvent
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks.domain.checklists import ChecklistItemChange
from apps.tasks.domain.exceptions import ChecklistItemChanged, TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import task_gateway
from apps.tasks.models import Task
from apps.tasks.usecases import set_checklist_item
from apps.workspaces.factories import WorkspaceFactory, a_person

DESCRIPTION = "Release:\n- [x] Domain\n- [ ] Use case\n- [ ] UI"
CHECK_USE_CASE = ChecklistItemChange(1, "Use case", checked=True)


def _description(task_id: int) -> str:
    return Task.objects.get(pk=task_id).description


def _workspace_id(task: Task) -> int:
    return task.column.board.workspace_id


@pytest.fixture
def task() -> Task:
    return TaskFactory.create(title="Ship K34", description=DESCRIPTION)


@pytest.mark.integration
@pytest.mark.django_db
class TestSetChecklistItem:
    def test_checks_the_item_in_the_stored_markdown(self, task: Task) -> None:
        updated = set_checklist_item.execute(
            _workspace_id(task), task.pk, CHECK_USE_CASE, actor=a_person()
        )

        expected = "Release:\n- [x] Domain\n- [x] Use case\n- [ ] UI"
        assert _description(task.pk) == expected
        assert (updated.pk, updated.description) == (task.pk, expected)

    def test_unchecks_an_item(self, task: Task) -> None:
        set_checklist_item.execute(
            _workspace_id(task), task.pk, ChecklistItemChange(0, "Domain", False), actor=a_person()
        )

        assert _description(task.pk) == "Release:\n- [ ] Domain\n- [ ] Use case\n- [ ] UI"

    def test_records_who_set_which_item(self, task: Task) -> None:
        editor = a_person()

        set_checklist_item.execute(_workspace_id(task), task.pk, CHECK_USE_CASE, actor=editor)

        assert timeline(task.pk) == [
            (
                "edited",
                editor,
                "",
                {
                    "fields": ["description"],
                    "checklist_item": {"index": 1, "text": "Use case", "checked": True},
                },
            )
        ]

    def test_an_item_already_in_that_state_writes_nothing(self, task: Task) -> None:
        updated = set_checklist_item.execute(
            _workspace_id(task), task.pk, ChecklistItemChange(0, "Domain", True), actor=a_person()
        )

        assert (_description(task.pk), updated.description) == (DESCRIPTION, DESCRIPTION)
        assert timeline(task.pk) == []

    def test_a_stale_item_is_a_conflict_and_keeps_the_other_edit(self, task: Task) -> None:
        # Someone renamed the item after the caller read it: writing would
        # undo their edit, so nothing is written.
        task_gateway.update_fields(task.pk, {"description": "- [ ] Domain\n- [ ] Use case (v2)"})

        with pytest.raises(ChecklistItemChanged):
            set_checklist_item.execute(
                _workspace_id(task), task.pk, CHECK_USE_CASE, actor=a_person()
            )

        assert _description(task.pk) == "- [ ] Domain\n- [ ] Use case (v2)"
        assert activity_count() == 0

    def test_hides_a_task_of_another_workspace_like_a_missing_one(self, task: Task) -> None:
        other = WorkspaceFactory.create().id

        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            set_checklist_item.execute(other, task.pk, CHECK_USE_CASE, actor=a_person())
        with pytest.raises(TaskNotFound):
            set_checklist_item.execute(
                _workspace_id(task), task.pk + 1, CHECK_USE_CASE, actor=a_person()
            )

        assert _description(task.pk) == DESCRIPTION

    def test_replay_without_an_event_ends_in_the_same_state(self, task: Task) -> None:
        for _ in range(2):
            set_checklist_item.execute(
                _workspace_id(task), task.pk, CHECK_USE_CASE, actor=a_person()
            )

        assert _description(task.pk) == "Release:\n- [x] Domain\n- [x] Use case\n- [ ] UI"
        assert len(timeline(task.pk)) == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestSetChecklistItemEvents:
    """The MCP tool keys each call by (agent, event_id)."""

    def test_idempotent_replay_records_one_entry_and_one_event(self, task: Task) -> None:
        agent = AgentFactory.create(workspace_id=_workspace_id(task))
        event = agent_event(agent.id, "check-1")

        for _ in range(2):
            set_checklist_item.execute(
                _workspace_id(task), task.pk, CHECK_USE_CASE, actor=Actor.agent(agent.id),
                event=event,
            )  # fmt: skip

        assert _description(task.pk) == "Release:\n- [x] Domain\n- [x] Use case\n- [ ] UI"
        assert len(timeline(task.pk)) == 1
        assert ProcessedEvent.objects.filter(agent=agent, event_id="check-1").count() == 1

    def test_replay_does_not_undo_a_later_change(self, task: Task) -> None:
        # The agent's response was lost; meanwhile a person unchecked the
        # item. The replay answers with the current task and changes nothing.
        agent = AgentFactory.create(workspace_id=_workspace_id(task))
        event = agent_event(agent.id, "check-1")
        workspace_id = _workspace_id(task)
        set_checklist_item.execute(
            workspace_id, task.pk, CHECK_USE_CASE, actor=Actor.agent(agent.id), event=event
        )
        set_checklist_item.execute(
            workspace_id,
            task.pk,
            ChecklistItemChange(1, "Use case", checked=False),
            actor=a_person(),
        )

        replayed = set_checklist_item.execute(
            workspace_id, task.pk, CHECK_USE_CASE, actor=Actor.agent(agent.id), event=event
        )

        assert _description(task.pk) == DESCRIPTION
        assert replayed.description == DESCRIPTION
        assert len(timeline(task.pk)) == 2

    def test_a_conflict_releases_the_event_id_for_a_retry(self, task: Task) -> None:
        agent = AgentFactory.create(workspace_id=_workspace_id(task))
        event = agent_event(agent.id, "check-1")
        stale = ChecklistItemChange(1, "Old text", checked=True)

        with pytest.raises(ChecklistItemChanged):
            set_checklist_item.execute(
                _workspace_id(task), task.pk, stale, actor=Actor.agent(agent.id), event=event
            )
        set_checklist_item.execute(
            _workspace_id(task), task.pk, CHECK_USE_CASE, actor=Actor.agent(agent.id), event=event
        )

        assert _description(task.pk) == "Release:\n- [x] Domain\n- [x] Use case\n- [ ] UI"

    def test_a_replay_still_hides_a_task_of_another_workspace(self, task: Task) -> None:
        agent = AgentFactory.create(workspace_id=_workspace_id(task))
        event = agent_event(agent.id, "check-1")
        set_checklist_item.execute(
            _workspace_id(task), task.pk, CHECK_USE_CASE, actor=Actor.agent(agent.id), event=event
        )

        with pytest.raises(TaskNotFound):
            set_checklist_item.execute(
                WorkspaceFactory.create().id,
                task.pk,
                CHECK_USE_CASE,
                actor=Actor.agent(agent.id),
                event=event,
            )
