import pytest

from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.boards.gateways import board_field_gateway
from apps.boards.models import BoardField
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import field_value_gateway
from apps.tasks.models import Task, TaskFieldValue

DEADLINE = FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE)
ESTIMATE = FieldSpec(key="estimate", name="Estimate", type=FieldType.NUMBER)


def _fields(task: Task, *specs: FieldSpec) -> dict[str, int]:
    board_field_gateway.replace_fields(task.board_id, specs)
    return {row.key: row.pk for row in BoardField.objects.filter(board_id=task.board_id)}


@pytest.mark.integration
@pytest.mark.django_db
class TestSetAndClear:
    def test_set_writes_then_replaces_the_one_value(self) -> None:
        task = TaskFactory.create()
        ids = _fields(task, DEADLINE)

        field_value_gateway.set_value(task.pk, ids["deadline"], "2026-11-28")
        field_value_gateway.set_value(task.pk, ids["deadline"], "2026-12-01")

        assert list(TaskFieldValue.objects.filter(task=task).values_list("value", flat=True)) == [
            "2026-12-01"
        ]
        assert field_value_gateway.current_values(task.pk) == {"deadline": "2026-12-01"}

    def test_clear_deletes_the_row(self) -> None:
        task = TaskFactory.create()
        ids = _fields(task, DEADLINE, ESTIMATE)
        field_value_gateway.set_value(task.pk, ids["deadline"], "2026-11-28")
        field_value_gateway.set_value(task.pk, ids["estimate"], "3")

        field_value_gateway.clear_value(task.pk, ids["deadline"])

        assert field_value_gateway.current_values(task.pk) == {"estimate": "3"}


@pytest.mark.integration
@pytest.mark.django_db
class TestActiveValues:
    def test_lists_the_board_s_values_by_task_in_field_order_without_archived_fields(
        self,
    ) -> None:
        first = TaskFactory.create()
        second = TaskFactory.create(column=first.column)
        ids = _fields(first, ESTIMATE, DEADLINE)
        for task, key, value in [
            (first, "deadline", "2026-11-28"),
            (first, "estimate", "3"),
            (second, "estimate", "1.5"),
        ]:
            field_value_gateway.set_value(task.pk, ids[key], value)
        other = TaskFactory.create()
        field_value_gateway.set_value(other.pk, _fields(other, DEADLINE)["deadline"], "2027-01-01")

        rows = field_value_gateway.active_values(first.board_id)

        assert [(r.task_id, r.field.key, r.value) for r in rows] == [
            (first.pk, "estimate", "3"),
            (first.pk, "deadline", "2026-11-28"),
            (second.pk, "estimate", "1.5"),
        ]
        board_field_gateway.replace_fields(first.board_id, (DEADLINE,))
        assert [r.field.key for r in field_value_gateway.active_values(first.board_id)] == [
            "deadline"
        ]

    def test_narrows_to_one_task(self) -> None:
        first = TaskFactory.create()
        second = TaskFactory.create(column=first.column)
        ids = _fields(first, ESTIMATE)
        field_value_gateway.set_value(first.pk, ids["estimate"], "3")
        field_value_gateway.set_value(second.pk, ids["estimate"], "4")

        rows = field_value_gateway.active_values(first.board_id, task_id=second.pk)

        assert [(r.task_id, r.value) for r in rows] == [(second.pk, "4")]


@pytest.mark.integration
@pytest.mark.django_db
class TestCardFaceValues:
    def test_reads_only_on_card_active_fields_by_task_in_field_order(self) -> None:
        first = TaskFactory.create()
        second = TaskFactory.create(column=first.column)
        risk = FieldSpec(
            key="risk", name="Risk", type=FieldType.SELECT, options=("Low",), on_card=True
        )
        due = FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE, on_card=True)
        ids = _fields(first, risk, ESTIMATE, due)
        for task, key, value in [
            (first, "deadline", "2026-11-28"),
            (first, "risk", "Low"),
            (first, "estimate", "3"),
            (second, "deadline", "2026-12-01"),
        ]:
            field_value_gateway.set_value(task.pk, ids[key], value)
        other = TaskFactory.create()
        other_ids = _fields(other, due)
        field_value_gateway.set_value(other.pk, other_ids["deadline"], "2026-01-01")

        values = field_value_gateway.card_face_values(first.board_id)

        assert values == {
            first.pk: [(risk, "Low"), (due, "2026-11-28")],
            second.pk: [(due, "2026-12-01")],
        }
        assert field_value_gateway.card_face_values(first.board_id, task_id=second.pk) == {
            second.pk: [(due, "2026-12-01")]
        }

    def test_leaves_out_an_archived_field(self) -> None:
        task = TaskFactory.create()
        due = FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE, on_card=True)
        ids = _fields(task, due)
        field_value_gateway.set_value(task.pk, ids["deadline"], "2026-11-28")
        board_field_gateway.replace_fields(task.board_id, ())

        assert field_value_gateway.card_face_values(task.board_id) == {}


@pytest.mark.integration
@pytest.mark.django_db
class TestValuesByTask:
    def test_reads_only_the_given_active_keys_of_the_board_by_task(self) -> None:
        first = TaskFactory.create()
        second = TaskFactory.create(column=first.column)
        ids = _fields(first, ESTIMATE, DEADLINE)
        field_value_gateway.set_value(first.pk, ids["deadline"], "2026-11-28")
        field_value_gateway.set_value(first.pk, ids["estimate"], "3")
        field_value_gateway.set_value(second.pk, ids["deadline"], "2026-12-01")
        other = TaskFactory.create()
        other_ids = _fields(other, DEADLINE)
        field_value_gateway.set_value(other.pk, other_ids["deadline"], "2026-11-28")

        assert field_value_gateway.values_by_task(first.board_id, ["deadline"]) == {
            first.pk: {"deadline": "2026-11-28"},
            second.pk: {"deadline": "2026-12-01"},
        }

    def test_an_archived_field_reads_nothing(self) -> None:
        task = TaskFactory.create()
        ids = _fields(task, ESTIMATE, DEADLINE)
        field_value_gateway.set_value(task.pk, ids["deadline"], "2026-11-28")
        board_field_gateway.replace_fields(task.board_id, (ESTIMATE,))

        assert field_value_gateway.values_by_task(task.board_id, ["deadline"]) == {}
