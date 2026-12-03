"""The open board's WebSocket (K38.5), through config.asgi as uvicorn runs
it, on the in-memory channel layer of the dev settings."""

import asyncio
import gc
import json
from collections.abc import Callable, Coroutine
from typing import Any

import pytest
from asgiref.testing import ApplicationCommunicator
from channels.layers import InMemoryChannelLayer
from django.contrib.auth.models import User
from django.test import Client
from redis.exceptions import ConnectionError as RedisConnectionError

from apps.boards.consumers import EXPIRED, NOT_FOUND, NOT_SIGNED_IN
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.domain.live import group_name
from apps.boards.factories import BoardFactory, BoardMemberFactory
from apps.boards.usecases import create_board, list_columns
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person
from config.asgi import application

ORIGIN = (b"origin", b"http://localhost")


class WebsocketCommunicator(ApplicationCommunicator):
    """Speaks the ASGI WebSocket protocol to an app, like channels.testing's
    class of the same name, which cannot be imported without daphne."""

    def __init__(self, app: object, path: str, headers: list[tuple[bytes, bytes]]) -> None:
        super().__init__(
            app,
            {
                "type": "websocket",
                "path": path,
                "raw_path": path.encode(),
                "query_string": b"",
                "headers": [(b"host", b"localhost"), *headers],
                "subprotocols": [],
                "client": ("127.0.0.1", 50000),
                "server": ("localhost", 8000),
            },
        )

    async def connect(self, timeout: float = 2) -> tuple[bool, int | None]:
        await self.send_input({"type": "websocket.connect"})
        message = await self.receive_output(timeout)
        if message["type"] == "websocket.close":
            await self.wait(timeout)
            return False, message.get("code", 1000)
        return True, None

    async def send_to(self, text_data: str) -> None:
        await self.send_input({"type": "websocket.receive", "text": text_data})

    async def receive_from(self, timeout: float = 2) -> str:
        message = await self.receive_output(timeout)
        assert message["type"] == "websocket.send", message
        return str(message["text"])

    async def disconnect(self, code: int = 1000) -> None:
        await self.send_input({"type": "websocket.disconnect", "code": code})
        await self.wait(1)


def session_cookie(user: User) -> tuple[bytes, bytes]:
    client = Client()
    client.force_login(user)
    return (b"cookie", f"sessionid={client.cookies['sessionid'].value}".encode())


def socket(board_id: int, *headers: tuple[bytes, bytes]) -> WebsocketCommunicator:
    return WebsocketCommunicator(application, f"/ws/b/{board_id}/", headers=[ORIGIN, *headers])


def run[T](scenario: Callable[[], Coroutine[Any, Any, T]]) -> T:
    return asyncio.run(scenario())


class Workspace:
    def __init__(self) -> None:
        self.person = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        self.id = self.person.membership.workspace_id
        self.board = create_board.execute(self.id, BoardData(name="Sales")).id
        self.column = list_columns.execute(self.id, self.board)[0].id

    def add_task(self, title: str = "Call") -> None:
        create_task.execute(self.id, self.column, TaskData(title=title), actor=a_person())


async def close_code(communicator: WebsocketCommunicator) -> int:
    connected, _ = await communicator.connect()
    assert connected
    message = await communicator.receive_output(timeout=2)
    await communicator.wait()
    assert message["type"] == "websocket.close"
    return int(message["code"])


async def _connects(communicator: WebsocketCommunicator) -> bool:
    connected, _ = await communicator.connect()
    await communicator.disconnect()
    return connected


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestBoardConsumer:
    def test_an_anonymous_socket_is_closed_with_4401(self) -> None:
        mine = Workspace()

        assert run(lambda: close_code(socket(mine.board))) == NOT_SIGNED_IN

    def test_a_board_of_another_workspace_is_closed_with_4404(self) -> None:
        mine, theirs = Workspace(), Workspace()

        code = run(lambda: close_code(socket(theirs.board, session_cookie(mine.person))))

        assert code == NOT_FOUND

    def test_a_private_board_the_person_is_not_on_is_closed_with_4404(self) -> None:
        # K395.5: like a board that does not exist; the owner and a board
        # member connect.
        mine = Workspace()
        secret = BoardFactory.create(
            workspace_id=mine.id, name="Secret", visibility=BoardVisibility.PRIVATE
        )
        insider = MembershipFactory.create(workspace_id=mine.id).user
        BoardMemberFactory.create(board=secret, person=insider)

        refused = run(lambda: close_code(socket(secret.id, session_cookie(mine.person))))
        opened = run(lambda: _connects(socket(secret.id, session_cookie(insider))))

        assert (refused, opened) == (NOT_FOUND, True)

    def test_a_foreign_origin_is_refused(self) -> None:
        mine = Workspace()
        communicator = WebsocketCommunicator(
            application,
            f"/ws/b/{mine.board}/",
            headers=[(b"origin", b"https://evil.example"), session_cookie(mine.person)],
        )

        connected, _ = run(communicator.connect)

        assert connected is False

    def test_answers_the_heartbeat(self) -> None:
        mine = Workspace()
        communicator = socket(mine.board, session_cookie(mine.person))

        async def scenario() -> str:
            await communicator.connect()
            await communicator.send_to(text_data="ping")
            answer = await communicator.receive_from(timeout=2)
            await communicator.disconnect()
            return answer

        assert run(scenario) == "pong"

    def test_a_committed_change_in_the_workspace_signals_once_and_others_never(self) -> None:
        mine, theirs = Workspace(), Workspace()
        mine_socket = socket(mine.board, session_cookie(mine.person))
        theirs_socket = socket(theirs.board, session_cookie(theirs.person))

        async def scenario() -> tuple[list[str], list[str]]:
            await mine_socket.connect()
            await theirs_socket.connect()
            # A use case from a sync thread, as views and MCP tools call it.
            await asyncio.to_thread(mine.add_task)
            got = [await mine_socket.receive_from(timeout=2)]
            got += [] if await mine_socket.receive_nothing(timeout=0.3) else ["more"]
            leaked = [] if await theirs_socket.receive_nothing(timeout=0.3) else ["leak"]
            await mine_socket.disconnect()
            await theirs_socket.disconnect()
            return got, leaked

        got, leaked = run(scenario)

        assert [json.loads(m) for m in got] == [{"type": "board.changed"}]
        assert leaked == []

    def test_an_old_connection_is_closed_so_the_page_signs_in_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("apps.boards.consumers.MAX_AGE_S", 0.1)
        mine = Workspace()
        communicator = socket(mine.board, session_cookie(mine.person))

        async def scenario() -> int:
            connected, _ = await communicator.connect()
            assert connected
            await asyncio.sleep(0.2)
            # The age is checked on the page's heartbeat: the close answers it.
            await communicator.send_to(text_data="ping")
            message = await communicator.receive_output(timeout=2)
            await communicator.wait()
            assert message["type"] == "websocket.close"
            return int(message["code"])

        assert run(scenario) == EXPIRED


class BrokenLayer(InMemoryChannelLayer):
    """A channel layer whose Redis is down: joining a group fails."""

    async def group_add(self, group: str, channel: str) -> None:
        raise RedisConnectionError("Error 61 connecting to redis:6379. Connection refused.")


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestBoardConsumerWithoutRedis:
    def test_the_handshake_is_refused_so_the_page_backs_off(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        # An accepted socket that then fails looks like a good connection to
        # the page, which reconnects at once: no accept unless it joined.
        monkeypatch.setattr("channels.consumer.get_channel_layer", lambda alias: BrokenLayer())
        mine = Workspace()
        communicator = socket(mine.board, session_cookie(mine.person))

        connected, _ = run(communicator.connect)

        assert connected is False
        assert caplog.text.count("Live updates unavailable") == 1

    def test_an_unknown_socket_path_is_refused_cleanly(self) -> None:
        connected, _ = run(
            WebsocketCommunicator(application, "/ws/nope/", headers=[ORIGIN]).connect
        )

        assert connected is False


class UnreachableLayer(InMemoryChannelLayer):
    """A channel layer whose Redis refuses every call, the socket's own
    channel included (what channels asks for before connect())."""

    async def new_channel(self, prefix: str = "specific.") -> str:
        raise RedisConnectionError("Error 61 connecting to redis:6379. Connection refused.")


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestSocketWhenRedisIsUnreachable:
    def test_is_refused_with_a_warning_not_a_crash(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr("channels.consumer.get_channel_layer", lambda alias: UnreachableLayer())
        mine = Workspace()
        communicator = socket(mine.board, session_cookie(mine.person))

        connected, _ = run(communicator.connect)

        assert connected is False
        assert caplog.text.count("Live updates unavailable") == 1


class FlakyLayer(InMemoryChannelLayer):
    """Redis just came back: the first join hits a connection the pool
    kept from before and fails, the next one works."""

    failures = 1

    async def group_add(self, group: str, channel: str) -> None:
        if FlakyLayer.failures:
            FlakyLayer.failures -= 1
            raise RedisConnectionError("Error UNKNOWN while writing to socket. Connection lost.")
        await super().group_add(group, channel)


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestSocketWhenRedisComesBack:
    def test_a_stale_connection_is_retried_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        layer = FlakyLayer()
        monkeypatch.setattr("channels.consumer.get_channel_layer", lambda alias: layer)
        mine = Workspace()
        communicator = socket(mine.board, session_cookie(mine.person))

        async def scenario() -> bool:
            connected, _ = await communicator.connect()
            await communicator.disconnect()
            return connected

        assert run(scenario) is True


class UvicornLikeServer:
    """The two sides of one socket as uvicorn 0.54 runs them. After its own
    close (keepalive_timeout: no pong, so conn.fail and close_sent = True,
    with no websocket.disconnect queued until connection_lost), another
    websocket.close from the app raises, as websockets_sansio_impl.send does.
    WebsocketCommunicator does not mimic that rule."""

    def __init__(self, board_id: int, *headers: tuple[bytes, bytes]) -> None:
        self.scope = {
            "type": "websocket",
            "path": f"/ws/b/{board_id}/",
            "raw_path": f"/ws/b/{board_id}/".encode(),
            "query_string": b"",
            "headers": [(b"host", b"localhost"), ORIGIN, *headers],
            "subprotocols": [],
            "client": ("127.0.0.1", 50000),
            "server": ("localhost", 8000),
        }
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.accepted = asyncio.Event()
        self.close_sent = False
        self.rejected: list[str] = []

    async def receive(self) -> dict[str, Any]:
        return await self.inbox.get()

    async def send(self, message: dict[str, Any]) -> None:
        if message["type"] == "websocket.accept":
            self.accepted.set()
        elif message["type"] == "websocket.close" and not self.close_sent:
            self.close_sent = True
        else:
            error = f"Unexpected ASGI message '{message['type']}', after sending 'websocket.close'."
            self.rejected.append(error)
            raise RuntimeError(error)

    def keepalive_timeout(self) -> None:
        self.close_sent = True


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestExpiryAfterTheServerClosed:
    def test_the_expiry_sends_no_second_close_after_a_keepalive_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # SYMBAN-A: the MAX_AGE_S timer closed a socket uvicorn had already
        # closed, in a task nobody awaits ("Task exception was never retrieved").
        monkeypatch.setattr("apps.boards.consumers.MAX_AGE_S", 0.05)
        mine = Workspace()
        server = UvicornLikeServer(mine.board, session_cookie(mine.person))

        async def scenario() -> list[str]:
            unhandled: list[str] = []
            loop = asyncio.get_running_loop()
            loop.set_exception_handler(lambda _loop, ctx: unhandled.append(str(ctx["message"])))
            app = asyncio.ensure_future(application(server.scope, server.receive, server.send))
            await server.inbox.put({"type": "websocket.connect"})
            await asyncio.wait_for(server.accepted.wait(), timeout=2)
            server.keepalive_timeout()
            await asyncio.sleep(0.3)
            await server.inbox.put({"type": "websocket.disconnect", "code": 1011})
            await asyncio.wait_for(app, timeout=2)
            gc.collect()
            await asyncio.sleep(0)
            return unhandled

        unhandled = run(scenario)

        assert server.rejected == [], f"BUG: close sent after the server closed: {server.rejected}"
        assert unhandled == [], f"BUG: unhandled task exception: {unhandled}"


async def send_after_keepalive_close(
    server: UvicornLikeServer,
    layer: InMemoryChannelLayer,
    workspace_id: int,
    signal: dict[str, Any],
) -> RuntimeError | None:
    """uvicorn closes on keepalive (no disconnect queued yet), `signal`
    lands in that window, then connection_lost's disconnect arrives.
    Returns the error the app ended with, as run_asgi sees it."""
    app = asyncio.ensure_future(application(server.scope, server.receive, server.send))
    await server.inbox.put({"type": "websocket.connect"})
    await asyncio.wait_for(server.accepted.wait(), timeout=2)
    server.keepalive_timeout()
    if signal["type"] == "board.changed":
        await layer.group_send(group_name(workspace_id), signal)
    else:
        await server.inbox.put(signal)
    await asyncio.sleep(0.1)
    await server.inbox.put({"type": "websocket.disconnect", "code": 1011})
    try:
        await asyncio.wait_for(app, timeout=2)
    except RuntimeError as error:
        return error
    return None


SIGNALS = pytest.mark.parametrize(
    "signal",
    [{"type": "board.changed"}, {"type": "websocket.receive", "text": "ping"}],
    ids=["board_changed", "ping"],
)


class BrokenSendServer(UvicornLikeServer):
    """A server whose send fails for a reason other than its own close."""

    async def send(self, message: dict[str, Any]) -> None:
        if message["type"] == "websocket.send":
            raise RuntimeError("Some other server failure.")
        await super().send(message)


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestSendAfterTheServerClosed:
    """BUG7: a send after uvicorn's keepalive close raises; the error
    escapes the consumer and disconnect() never leaves the group."""

    @SIGNALS
    def test_the_dead_channel_leaves_the_group(
        self, monkeypatch: pytest.MonkeyPatch, signal: dict[str, Any]
    ) -> None:
        layer = InMemoryChannelLayer()
        monkeypatch.setattr("channels.consumer.get_channel_layer", lambda alias: layer)
        mine = Workspace()
        server = UvicornLikeServer(mine.board, session_cookie(mine.person))

        run(lambda: send_after_keepalive_close(server, layer, mine.id, signal))

        left = list(layer.groups.get(group_name(mine.id), {}))
        assert left == [], f"BUG: dead channel still in the workspace group: {left}"

    @SIGNALS
    def test_the_app_ends_without_an_error(
        self, monkeypatch: pytest.MonkeyPatch, signal: dict[str, Any]
    ) -> None:
        layer = InMemoryChannelLayer()
        monkeypatch.setattr("channels.consumer.get_channel_layer", lambda alias: layer)
        mine = Workspace()
        server = UvicornLikeServer(mine.board, session_cookie(mine.person))

        error = run(lambda: send_after_keepalive_close(server, layer, mine.id, signal))

        assert error is None, f"BUG: 'Exception in ASGI application': {error!r}"

    @SIGNALS
    def test_any_other_send_error_still_propagates_and_leaves_the_group(
        self, monkeypatch: pytest.MonkeyPatch, signal: dict[str, Any]
    ) -> None:
        # Only uvicorn's own "after sending 'websocket.close'" means the
        # socket is gone; any other RuntimeError is a real failure to report.
        layer = InMemoryChannelLayer()
        monkeypatch.setattr("channels.consumer.get_channel_layer", lambda alias: layer)
        mine = Workspace()
        server = BrokenSendServer(mine.board, session_cookie(mine.person))

        error = run(lambda: send_after_keepalive_close(server, layer, mine.id, signal))

        assert str(error) == "Some other server failure."
        assert list(layer.groups.get(group_name(mine.id), {})) == []
