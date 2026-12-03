import uuid

import factory
from django.db.models import Max

from apps.boards.factories import ColumnFactory
from apps.tasks.models import Attachment, Task, TaskAssignee


class TaskFactory(factory.django.DjangoModelFactory[Task]):
    class Meta:
        model = Task

    column = factory.SubFactory(ColumnFactory)
    board = factory.SelfAttribute("column.board")
    # Unique across the test run, so never twice on one board (K68).
    key = factory.Sequence(lambda n: f"T{n + 1}")
    title = factory.Sequence(lambda n: f"Task {n}")
    # The column's next free position, as create_task picks it (K298).
    position = factory.LazyAttribute(lambda o: _next_position(getattr(o, "column_id", o.column.pk)))


def _next_position(column_id: int) -> int:
    last = Task.objects.filter(column_id=column_id).aggregate(last=Max("position"))["last"]
    return 0 if last is None else last + 1


class TaskAssigneeFactory(factory.django.DjangoModelFactory[TaskAssignee]):
    """An assignment written as is, with no board check: the shape of an
    agent assigned to another board's task before K57.3 refused that."""

    class Meta:
        model = TaskAssignee

    task = factory.SubFactory(TaskFactory)


class AttachmentFactory(factory.django.DjangoModelFactory[Attachment]):
    """An attachment row only, with no bytes stored: for gateway tests. Use
    cases attach through add_attachment (_attachment_helpers.attach)."""

    class Meta:
        model = Attachment

    id = factory.LazyFunction(uuid.uuid4)
    task = factory.SubFactory(TaskFactory)
    workspace = factory.SelfAttribute("task.column.board.workspace")
    filename = "a.png"
    content_type = "image/png"
    size = 1
    sha256 = "0" * 64
    storage_key = factory.LazyAttribute(lambda o: f"ws/{o.workspace.pk}/{o.id}")
    uploaded_by_kind = "person"
