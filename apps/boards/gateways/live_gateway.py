"""Live board updates (K38): the signal that something on a workspace's
boards changed. Every open board of the workspace listens on its group
(apps/boards/consumers.py) and re-reads /live, which answers 204 when its
own version did not move, so one group per workspace is enough and no
board data ever travels in the message."""

import asyncio
import logging
from typing import Any

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from redis.exceptions import RedisError

from apps.boards.domain.exceptions import LiveUpdatesUnavailable
from apps.boards.domain.live import group_name

logger = logging.getLogger(__name__)

BOARD_CHANGED = {"type": "board.changed"}
# How long a committed write may wait for the signal. It runs inside the
# request (on commit), holding its slot in the concurrency limit, so a
# Redis that accepts the connection and then hangs must not hold it longer.
SEND_TIMEOUT_S = 1.0


def workspace_changed(workspace_id: int) -> None:
    """Tell the workspace's open boards, once the transaction commits: a
    rollback sends nothing, and nobody re-reads a change not yet visible.
    A no-op without a channel layer (no REDIS_URL). A send that fails or
    takes over SEND_TIMEOUT_S is one warning line and never fails the
    change, which is already committed. It is not sent again: an open
    board with its socket up sees the change at its next safety check
    (tasks/live.js, every 60 s, K353), at a socket reconnect, when its tab
    comes back or its open card closes; one without a socket polls every
    8 s. robust=True is the last guard for anything else."""
    layer = get_channel_layer()
    if layer is None:
        return

    async def send() -> None:
        try:
            await asyncio.wait_for(
                layer.group_send(group_name(workspace_id), BOARD_CHANGED), SEND_TIMEOUT_S
            )
        except (TimeoutError, RedisError, OSError) as exc:
            logger.warning(
                "Live update not sent for workspace %s: %s %s",
                workspace_id,
                type(exc).__name__,
                exc,
            )

    transaction.on_commit(async_to_sync(send), robust=True)


# Any: channels' layers are untyped.
async def join(layer: Any, workspace_id: int, channel_name: str) -> None:
    """Put an open board's socket in its workspace's group. Tried twice:
    after Redis comes back, the first call can hit a connection the pool
    kept from before ("Connection lost"). Raises LiveUpdatesUnavailable
    when the layer's Redis cannot be reached."""
    for attempt in (1, 2):
        try:
            await layer.group_add(group_name(workspace_id), channel_name)
            return
        except (RedisError, OSError) as exc:
            if attempt == 2:
                raise LiveUpdatesUnavailable(str(exc)) from exc


# Any: raw ASGI callables (scope dict, receive/send coroutines).
def refused_when_unreachable(app: Any) -> Any:
    """Wrap the WebSocket app: when the layer's Redis cannot be reached
    (channels asks it for the socket's channel before the consumer runs,
    and the consumer joins the group before accepting), refuse the socket
    with one warning instead of a 500 and a traceback. The page backs off
    and polls meanwhile."""

    async def guarded(scope: dict[str, Any], receive: Any, send: Any) -> None:
        try:
            await app(scope, receive, send)
        except (LiveUpdatesUnavailable, RedisError, OSError) as exc:
            logger.warning("Live updates unavailable, refusing the socket: %s", exc)
            await send({"type": "websocket.close"})

    return guarded
