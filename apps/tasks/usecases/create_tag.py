from dataclasses import asdict

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.boards.gateways import board_gateway
from apps.tasks.domain.exceptions import BoardTagLimit
from apps.tasks.domain.tags import MAX_TAGS_PER_BOARD, TagData, normalize_tag_name, palette_color
from apps.tasks.gateways import tag_gateway
from apps.tasks.usecases._live import workspace_changed
from apps.tasks.usecases._tags import saved_tag
from core.user_action import user_action


@user_action("create_tag")
def execute(
    workspace_id: int,
    board_id: int,
    name: str,
    color: str,
    *,
    actor: Actor,
    event: AgentEvent | None = None,
) -> TagData:
    """Create a tag on a board of the caller's workspace.

    The name is trimmed, inner whitespace collapsed, and unique on the board
    ignoring case. Colour is a palette key. At most 50 tags on a board.
    Position is creation order, taken while the board row is locked.

    A replay of `event` returns the tag the first call created and creates
    none. A call that fails rolls the claim back, so the same event_id can
    be reused. K158.1 writes no timeline entry and publishes no webhook.

    Raises EmptyTagName, TagNameTooLong, InvalidTagName, InvalidTagColor,
    DuplicateTagName, BoardTagLimit, BoardNotFound, or the acting-board errors.
    """
    normalized = normalize_tag_name(name)
    key = palette_color(color)
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "create_tag"):
            return saved_tag(event)
        board = board_gateway.lock_board(workspace_id, board_id)
        check_acting_board.execute(actor, board.id)
        if tag_gateway.count_for_board(board.id) >= MAX_TAGS_PER_BOARD:
            raise BoardTagLimit()
        tag = tag_gateway.create(
            board.id, normalized, key, tag_gateway.next_position(board.id), actor
        )
        data = TagData(id=tag.id, name=tag.name, color=tag.color)
        if event is not None:
            event_gateway.save_result(event, {"tag": asdict(data)})
        workspace_changed(workspace_id)
        return data
