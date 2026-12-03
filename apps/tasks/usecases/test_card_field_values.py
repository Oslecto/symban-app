"""K257.2: a card's field values, written by update_task and create_task
and read by list_task_fields."""

import re
from unittest.mock import patch

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.agents.models import ProcessedEvent
from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.gateways import board_field_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import InvalidFieldValue, TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Task, TaskFieldValue
from apps.tasks.usecases import create_task, list_task_fields, update_task
from apps.workspaces.factories import a_person

DEADLINE = FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE)
ESTIMATE = FieldSpec(key="estimate", name="Estimate", type=FieldType.NUMBER)
RISK = FieldSpec(key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "High"))
NOTES = FieldSpec(key="notes", name="Notes", type=FieldType.LONG_TEXT)

DEADLINE_REF = {"key": "deadline", "name": "Deadline", "type": "date"}
RISK_REF = {"key": "risk", "name": "Risk", "type": "select"}


@pytest.fixture
def task() -> Task:
    task = TaskFactory.create()
    board_field_gateway.replace_fields(task.board_id, (DEADLINE, ESTIMATE, RISK, NOTES))
    return task


def _workspace(task: Task) -> int:
    return task.column.board.workspace_id


def _set(task: Task, fields: dict[str, object], actor: Actor | None = None) -> Task:
    return update_task.execute(
        _workspace(task), task.pk, TaskEdit(fields=fields), actor=actor or a_person()
    )


def _stored(task: Task) -> dict[str, str]:
    rows = TaskFieldValue.objects.filter(task=task).values_list("field__key", "value")
    return dict(rows)


def _field_entries(task: Task) -> list[tuple[str, dict[str, object]]]:
    return [
        (kind, payload)
        for kind, _, _, payload in timeline(task.pk)
        if payload.get("fields") == ["card_field"]
    ]


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateTaskFields:
    def test_sets_changes_and_clears_values(self, task: Task) -> None:
        _set(task, {"deadline": "2026-11-28", "estimate": 3, "risk": "high"})
        assert _stored(task) == {"deadline": "2026-11-28", "estimate": "3", "risk": "High"}

        _set(task, {"deadline": "2026-12-01", "risk": None, "estimate": ""})

        assert _stored(task) == {"deadline": "2026-12-01"}

    def test_one_entry_per_value_that_changed_in_field_order(self, task: Task) -> None:
        editor = a_person()
        _set(task, {"risk": "Low", "deadline": "2026-11-28"}, actor=editor)
        _set(task, {"risk": None, "deadline": "2026-11-28", "notes": "Long\nnotes"}, actor=editor)

        assert timeline(task.pk) == [
            (
                "edited",
                editor,
                "",
                {
                    "fields": ["card_field"],
                    "card_field": DEADLINE_REF,
                    "cleared": False,
                    "value": "2026-11-28",
                },
            ),
            (
                "edited",
                editor,
                "",
                {
                    "fields": ["card_field"],
                    "card_field": RISK_REF,
                    "cleared": False,
                    "value": "Low",
                },
            ),
            (
                "edited",
                editor,
                "",
                {"fields": ["card_field"], "card_field": RISK_REF, "cleared": True},
            ),
            (
                "edited",
                editor,
                "",
                {
                    "fields": ["card_field"],
                    "card_field": {"key": "notes", "name": "Notes", "type": "long_text"},
                    "cleared": False,
                },
            ),
        ]

    def test_idempotent_update_task_same_values_write_no_entry(self, task: Task) -> None:
        _set(task, {"deadline": "2026-11-28", "estimate": "2.50"})
        before = activity_count()

        module = "apps.tasks.usecases._card_field_values"
        with patch(f"{module}.publish_task_event.execute") as publish:
            _set(task, {"deadline": "2026-11-28", "estimate": 2.5, "risk": None})

        assert activity_count() == before
        publish.assert_not_called()
        assert _stored(task) == {"deadline": "2026-11-28", "estimate": "2.5"}

    def test_publishes_task_edited_per_entry_and_signals_the_board_once(self, task: Task) -> None:
        editor = a_person()
        module = "apps.tasks.usecases"
        with (
            patch(f"{module}._card_field_values.publish_task_event.execute") as publish,
            patch(f"{module}.update_task.task_changed") as changed,
        ):
            _set(task, {"deadline": "2026-11-28", "risk": "Low"}, actor=editor)

        assert [call.args for call in publish.call_args_list] == [
            (editor, DispatchEvent.TASK_EDITED, task.pk),
            (editor, DispatchEvent.TASK_EDITED, task.pk),
        ]
        changed.assert_called_once_with(task.pk)

    def test_title_and_fields_in_one_call(self, task: Task) -> None:
        _set_both = update_task.execute(
            _workspace(task),
            task.pk,
            TaskEdit(title="Ship it", fields={"risk": "High"}),
            actor=a_person(),
        )

        assert _set_both.title == "Ship it"
        assert _stored(task) == {"risk": "High"}
        assert [payload["fields"] for _, _, _, payload in timeline(task.pk)] == [
            ["title"],
            ["card_field"],
        ]

    @pytest.mark.parametrize(
        ("fields", "message"),
        [
            ({"deadline": "2026-11-28", "risk": "Medium"}, "“Risk” takes one of: Low, High."),
            ({"due": "2026-11-28"}, "This board has no field “due”."),
            ({"estimate": "lots"}, "“Estimate” takes a number."),
        ],
    )
    def test_an_invalid_value_writes_nothing(
        self, task: Task, fields: dict[str, object], message: str
    ) -> None:
        before = activity_count()

        with pytest.raises(InvalidFieldValue, match=re.escape(message)):
            update_task.execute(
                _workspace(task),
                task.pk,
                TaskEdit(title="Renamed", fields=fields),
                actor=a_person(),
            )

        assert _stored(task) == {}
        assert activity_count() == before
        assert Task.objects.get(pk=task.pk).title == task.title

    def test_an_archived_field_takes_no_value_and_keeps_its_own(self, task: Task) -> None:
        _set(task, {"deadline": "2026-11-28"})
        board_field_gateway.replace_fields(task.board_id, (ESTIMATE,))

        with pytest.raises(InvalidFieldValue, match=re.escape("The field “deadline” is archived.")):
            _set(task, {"deadline": "2026-12-01"})

        assert _stored(task) == {"deadline": "2026-11-28"}

    def test_another_board_s_field_is_unknown(self, task: Task) -> None:
        other = TaskFactory.create(column__board__workspace=task.column.board.workspace)

        with pytest.raises(
            InvalidFieldValue, match=re.escape("This board has no field “deadline”.")
        ):
            _set(other, {"deadline": "2026-11-28"})


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateTaskFields:
    def test_creates_the_task_with_its_values_and_an_entry_each(self, task: Task) -> None:
        agent = AgentFactory.create(board=task.column.board)

        created = create_task.execute(
            _workspace(task),
            task.column_id,
            TaskData(title="New"),
            agent_event(agent.pk, "c1"),
            actor=Actor.agent(agent.pk),
            fields={"risk": "low", "deadline": "2026-11-28"},
        )

        assert _stored(created) == {"deadline": "2026-11-28", "risk": "Low"}
        assert [kind for kind, *_ in timeline(created.pk)] == ["created", "edited", "edited"]

    def test_replay_create_task_with_fields_adds_no_entry_or_event(self, task: Task) -> None:
        agent = AgentFactory.create(board=task.column.board)

        def create() -> Task:
            return create_task.execute(
                _workspace(task),
                task.column_id,
                TaskData(title="New"),
                agent_event(agent.pk, "c1"),
                actor=Actor.agent(agent.pk),
                fields={"deadline": "2026-11-28"},
            )

        module = "apps.tasks.usecases._card_field_values"
        with patch(f"{module}.publish_task_event.execute") as publish:
            first, again = create(), create()

        assert again.pk == first.pk
        assert Task.objects.filter(title="New").count() == 1
        assert len(_field_entries(first)) == 1
        # One task.created and one task.edited, both from the first call.
        assert [call.args[1] for call in publish.call_args_list] == [
            DispatchEvent.TASK_CREATED,
            DispatchEvent.TASK_EDITED,
        ]
        assert ProcessedEvent.objects.filter(agent=agent, event_id="c1").count() == 1

    def test_an_invalid_value_creates_no_task(self, task: Task) -> None:
        agent = AgentFactory.create(board=task.column.board)
        tasks = Task.objects.count()

        with pytest.raises(InvalidFieldValue):
            create_task.execute(
                _workspace(task),
                task.column_id,
                TaskData(title="New"),
                agent_event(agent.pk, "c2"),
                actor=Actor.agent(agent.pk),
                fields={"deadline": "tomorrow"},
            )

        assert Task.objects.count() == tasks
        assert not ProcessedEvent.objects.filter(agent=agent, event_id="c2").exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestListTaskFields:
    def test_reads_the_filled_values_of_active_fields_by_task(self, task: Task) -> None:
        other = TaskFactory.create(column=task.column)
        _set(task, {"estimate": "2.5", "deadline": "2026-11-28", "risk": "High"})
        _set(other, {"estimate": 3})
        board_field_gateway.replace_fields(task.board_id, (DEADLINE, ESTIMATE, NOTES))

        values = list_task_fields.execute(_workspace(task), task.board_id)

        assert values == {
            task.pk: {"deadline": "2026-11-28", "estimate": 2.5},
            other.pk: {"estimate": 3},
        }
        assert list(values[task.pk]) == ["deadline", "estimate"]

    def test_reads_one_task_s_values(self, task: Task) -> None:
        other = TaskFactory.create(column=task.column)
        _set(task, {"estimate": 1})
        _set(other, {"estimate": 2})

        assert list_task_fields.for_task(_workspace(task), other.pk) == {"estimate": 2}
        assert (
            list_task_fields.for_task(_workspace(task), TaskFactory.create(column=task.column).pk)
            == {}
        )

    def test_a_task_of_another_workspace_is_not_found(self, task: Task) -> None:
        with pytest.raises(TaskNotFound):
            list_task_fields.for_task(_workspace(TaskFactory.create()), task.pk)

    def test_a_board_of_another_workspace_is_not_found(self, task: Task) -> None:
        stranger = TaskFactory.create()

        with pytest.raises(BoardNotFound):
            list_task_fields.execute(_workspace(stranger), task.board_id)
