from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.tasks.domain.exceptions import TagNotFound
from apps.tasks.domain.tags import DeletedTag
from apps.tasks.gateways import tag_gateway
from apps.tasks.usecases._live import workspace_changed
from core.user_action import user_action


@user_action("delete_tag")
def execute(
    workspace_id: int,
    tag_id: int,
    *,
    actor: Actor,
    event: AgentEvent | None = None,
) -> DeletedTag:
    """Hard-delete a tag and every task link, and report how many tasks
    lost it. There is no confirm step here: the call is the confirmation.

    A replay of `event` returns the first count and deletes nothing more.
    A missing tag rolls the claim back. K158.1 writes no timeline entry.

    Raises TagNotFound (also another workspace) or the acting-board errors.
    """
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "delete_tag"):
            removed = event_gateway.get_result(event)["removed_from_tasks"]
            return DeletedTag(removed_from_tasks=int(removed))
        tag = tag_gateway.lock(workspace_id, tag_id)
        if tag is None:
            raise TagNotFound()
        check_acting_board.execute(actor, tag.board_id)
        removed = tag_gateway.count_links(tag.id)
        tag_gateway.delete(tag.id)
        if event is not None:
            event_gateway.save_result(event, {"removed_from_tasks": removed})
        workspace_changed(workspace_id)
        return DeletedTag(removed_from_tasks=removed)
