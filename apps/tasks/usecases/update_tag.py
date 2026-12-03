from dataclasses import asdict

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.tasks.domain.exceptions import TagChangeRequired, TagNotFound
from apps.tasks.domain.tags import TagData, normalize_tag_name, palette_color
from apps.tasks.gateways import tag_gateway
from apps.tasks.usecases._live import workspace_changed
from apps.tasks.usecases._tags import saved_tag
from core.user_action import user_action


@user_action("update_tag")
def execute(
    workspace_id: int,
    tag_id: int,
    name: str | None,
    color: str | None,
    *,
    actor: Actor,
    event: AgentEvent | None = None,
) -> TagData:
    """Rename and/or recolour a tag. A field left as None keeps its value.
    The new name and colour follow create_tag's rules and apply to every
    task that carries the tag, because they share the row.

    A replay of `event` returns the first call's tag and changes nothing.
    K158.1 writes no timeline entry.

    Raises TagChangeRequired when both fields are None, TagNotFound (also
    another workspace), DuplicateTagName, the name and colour errors, or
    the acting-board errors.
    """
    if name is None and color is None:
        raise TagChangeRequired()
    normalized = None if name is None else normalize_tag_name(name)
    key = None if color is None else palette_color(color)
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "update_tag"):
            return saved_tag(event)
        tag = tag_gateway.lock(workspace_id, tag_id)
        if tag is None:
            raise TagNotFound()
        check_acting_board.execute(actor, tag.board_id)
        tag_gateway.update(tag.id, name=normalized, color=key)
        fresh = tag_gateway.get(tag.id)
        data = TagData(id=fresh.id, name=fresh.name, color=fresh.color)
        if event is not None:
            event_gateway.save_result(event, {"tag": asdict(data)})
        workspace_changed(workspace_id)
        return data
