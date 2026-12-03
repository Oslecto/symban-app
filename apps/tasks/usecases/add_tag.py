from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.tasks.domain.exceptions import TagNotOnBoard, TaskNotFound, TaskTagLimit
from apps.tasks.domain.tags import MAX_TAGS_PER_TASK, TagData
from apps.tasks.gateways import tag_gateway, task_gateway
from apps.tasks.usecases._live import workspace_changed
from apps.tasks.usecases._tags import task_tags
from core.user_action import user_action


@user_action("add_tag")
def execute(workspace_id: int, task_id: int, tag_id: int, *, actor: Actor) -> tuple[TagData, ...]:
    """Attach a tag of the task's board. Already attached is a no-op, so a
    retry links it once. At most 20 tags on a task. The task row is locked,
    so two adds cannot both pass the cap.

    No event_id: the link is the state, and attaching twice ends there.
    K158.1 writes no timeline entry.

    Raises TaskNotFound, TagNotOnBoard (missing, or another board, including
    another workspace), TaskTagLimit, or the acting-board errors.
    """
    with transaction.atomic():
        task = task_gateway.lock_task(workspace_id, task_id)
        if task is None:
            raise TaskNotFound()
        check_acting_board.execute(actor, task.board_id)
        tag = tag_gateway.find(tag_id)
        if tag is None or tag.board_id != task.board_id:
            raise TagNotOnBoard()
        if not tag_gateway.linked(task.id, tag.id):
            if tag_gateway.count_for_task(task.id) >= MAX_TAGS_PER_TASK:
                raise TaskTagLimit()
            tag_gateway.link(task.id, tag.id, task.board_id, actor)
            workspace_changed(workspace_id)
        return task_tags(task.id)
