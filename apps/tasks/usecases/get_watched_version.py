import logging
from datetime import datetime

from django.conf import settings
from django.utils import timezone

from apps.boards.domain.exceptions import BoardNotFound, TooManyWatches
from apps.boards.domain.watch import WATCH_LIMIT, key_matches, retry_after, watcher_name
from apps.boards.gateways import board_gateway
from apps.integrations.domain.exceptions import RateLimitUnavailable
from apps.integrations.gateways import ratelimit_gateway
from apps.tasks.domain.board_versions import BoardVersion
from apps.tasks.usecases import get_board_version
from core.user_action import user_action

logger = logging.getLogger(__name__)


# The same capability as the MCP tool: read the board's version. The URL
# only lets a script without a token do it (K284).
@user_action("get_board_version")
def execute(board_id: int, key: str, client_ip: str) -> BoardVersion:
    """The board's version for its public URL (K284): get_board_version's
    answer, of which the URL shows only `version` and `attention_version`,
    for anyone holding the board's watch key.

    Counted first, before the database is read: more than WATCH_LIMIT
    calls a minute for one connection and board raise TooManyWatches,
    wrong keys included (K284.2: one counter whatever the key). With the counter's Redis down the call goes
    through (the key already bounds who can call). A missing board, one
    with no key yet, an archived board and a wrong key all raise the same
    BoardNotFound, so the URL tells nothing about which it was."""
    at = timezone.now()
    _count(watcher_name(settings.SECRET_KEY, client_ip, board_id), at)
    board = board_gateway.watched_board(board_id)
    if board is None or board.archived_at is not None or not key_matches(board.watch_key, key):
        raise BoardNotFound("Board not found.")
    return get_board_version.execute(board.workspace_id, board_id)


def _count(name: str, at: datetime) -> None:
    try:
        calls = ratelimit_gateway.hit(WATCH_LIMIT, name, at)
    except RateLimitUnavailable:
        logger.warning("Board watch rate limit: Redis unreachable, limit skipped.")
        return
    if calls > WATCH_LIMIT.limit:
        raise TooManyWatches(retry_after(at))
