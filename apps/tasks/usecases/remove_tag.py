from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.tasks.domain.exceptions import TagNotOnBoard, TaskNotFound
from apps.tasks.domain.tags import TagData
from apps.tasks.gateways import tag_gateway, task_gateway
from apps.tasks.usecases._live import workspace_changed
from apps.tasks.usecases._tags import task_tags
from core.user_action import user_action


@user_action("remove_tag")
def execute(workspace_id: int, task_id: int, tag_id: int, *, actor: Actor) -> tuple[TagData, ...]:
    """Detach a tag of the task's board. Not attached is a no-op. A tag
    from another board is refused, same as add_tag. K158.1 writes no
    timeline entry.

    Raises TaskNotFound, TagNotOnBoard, or the acting-board errors.
    """
    with transaction.atomic():
        task = task_gateway.lock_task(workspace_id, task_id)
        if task is None:
            raise TaskNotFound()
        check_acting_board.execute(actor, task.board_id)
        tag = tag_gateway.find(tag_id)
        if tag is None or tag.board_id != task.board_id:
            raise TagNotOnBoard()
        if tag_gateway.unlink(task.id, tag.id):
            workspace_changed(workspace_id)
        return task_tags(task.id)
