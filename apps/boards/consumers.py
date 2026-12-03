"""The open board's WebSocket (K38): the WebSocket analogue of views.py.
It only listens: when anything on the workspace's boards changes,
live_gateway sends `board.changed` to the workspace's group and this
passes it on; the page then re-reads /live, authenticated and scoped like
any request. Nothing about the board travels on the socket.

Close codes the page acts on (tasks/live.js):
- 4401: not signed in. The page shows "signed out" and stops.
- 4404: the board is not in the person's workspace, or is a private board
  they are not on (K395.5, check_reach: the same answer). Stops.
- 4000: the connection is older than MAX_AGE_S, sent in answer to the
  page's ping (every 25 s) instead of the pong. The page reconnects at
  once, which signs it in again, so an expired session stops getting
  signals within MAX_AGE_S plus one heartbeat.
The socket is accepted before a refusal: a close code only reaches the
page on an open socket (closing during the handshake is a bare 403). A
valid socket is accepted only once it joined the group: when Redis is
down the handshake is refused, so the page backs off and polls instead
of reconnecting at once to a socket that cannot get any signal.

Someone who loses access to a board while its socket is open keeps getting
the bare `board.changed` signal until the socket's next renewal (at most
MAX_AGE_S plus one heartbeat), which checks again and closes with 4404. The
signal carries nothing: what the page re-reads on it (/live) is checked on
every request (BoardReachMiddleware) and answers 404 at once.

Like worker.py, this non-HTTP adapter talks to the live gateway itself:
joining a channel group is transport, with no use case behind it.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from channels.db import database_sync_to_async
from channels.exceptions import StopConsumer
from channels.generic.websocket import AsyncWebsocketConsumer

from apps.agents.usecases import check_reach
from apps.boards.domain.access import Viewer
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.domain.live import group_name
from apps.boards.gateways import live_gateway
from apps.workspaces.usecases import get_current_workspace
from core.people import person_from_user

logger = logging.getLogger(__name__)

NOT_SIGNED_IN = 4401
NOT_FOUND = 4404
EXPIRED = 4000
MAX_AGE_S = 300

AsgiSend = Callable[[dict[str, Any]], Awaitable[None]]

# uvicorn 0.54 (websockets_sansio_impl) closes the socket on its own when the
# keepalive ping gets no answer, but queues websocket.disconnect only a tick
# later, in connection_lost. A send in that window raises a RuntimeError with
# this text instead of the OSError the ASGI spec asks for (BUG7, SYMBAN-A).
# Only this exact message means "the server already closed"; any other
# RuntimeError is a real failure and propagates.
SERVER_ALREADY_CLOSED = "after sending 'websocket.close'"


def _stop_when_server_closed(send: AsgiSend) -> AsgiSend:
    """The ASGI send, ending the consumer once uvicorn has closed the socket."""

    async def send_or_stop(message: dict[str, Any]) -> None:
        try:
            await send(message)
        except RuntimeError as error:
            if SERVER_ALREADY_CLOSED not in str(error):
                raise
            raise StopConsumer from error

    return send_or_stop


def _workspace_of_board(
    user: Any, board_id: int
) -> int | None:  # Any: Django's user or AnonymousUser
    """The person's workspace when the board is in it and they open it
    (K395.5: the pages' and the MCP's check), else None."""
    person = person_from_user(user)
    if person is None:
        return None
    workspace_id = get_current_workspace.execute(person).pk
    try:
        check_reach.board(Viewer(workspace_id, person_id=person.id), board_id)
    except BoardNotFound:
        return None
    return workspace_id


class BoardConsumer(AsyncWebsocketConsumer):
    group: str | None = None
    accepted_at: float = 0.0

    async def __call__(self, scope: dict[str, Any], receive: Any, send: AsgiSend) -> None:
        # Any: channels hands receive through untyped.
        # The group is left on every exit, not only on websocket.disconnect:
        # an error out of a handler ends the consumer before disconnect()
        # runs, and the dead channel would stay in the group until Redis'
        # group_expiry (24 h). The error itself still propagates.
        try:
            await super().__call__(scope, receive, _stop_when_server_closed(send))
        finally:
            if self.group is not None:
                await self.channel_layer.group_discard(self.group, self.channel_name)

    async def connect(self) -> None:
        user = self.scope.get("user")
        if user is None or not user.is_authenticated:
            await self.refuse(NOT_SIGNED_IN)
            return
        board_id = self.scope["url_route"]["kwargs"]["board_id"]
        workspace_id = await database_sync_to_async(_workspace_of_board)(user, board_id)
        if workspace_id is None:
            await self.refuse(NOT_FOUND)
            return
        # LiveUpdatesUnavailable propagates: the socket is not accepted yet,
        # and live_gateway.refused_when_unreachable refuses it with one line.
        await live_gateway.join(self.channel_layer, workspace_id, self.channel_name)
        self.group = group_name(workspace_id)
        await self.accept()
        self.accepted_at = asyncio.get_running_loop().time()

    async def refuse(self, code: int) -> None:
        """Accept to close with a code the page can read."""
        await self.accept()
        await self.close(code=code)

    async def receive(self, text_data: str | None = None, bytes_data: bytes | None = None) -> None:
        # The page's heartbeat: the Railway proxy drops a silent connection.
        if text_data != "ping":
            return
        # The age is checked on the page's ping, not by a timer: a timer's
        # close runs in a task nobody awaits and can land after uvicorn
        # closed the socket itself (keepalive timeout), which raises
        # (SYMBAN-A). A ping proves the socket is still open.
        if asyncio.get_running_loop().time() - self.accepted_at >= MAX_AGE_S:
            await self.close(code=EXPIRED)
        else:
            await self.send(text_data="pong")

    async def board_changed(self, event: dict[str, str]) -> None:
        await self.send(text_data='{"type": "board.changed"}')


class NoSuchSocket(AsyncWebsocketConsumer):
    """Any WebSocket path but a board's: refused at the handshake."""

    async def connect(self) -> None:
        await self.close()
