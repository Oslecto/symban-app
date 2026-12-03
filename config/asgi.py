"""
ASGI config for the kanban.ia project.

It exposes the ASGI callable as a module-level variable named ``application``.
HTTP goes to Django. WebSocket (live board updates, K38) reaches the board
consumer only when a channel layer is configured (REDIS_URL in production):
without one there is nothing to listen to, the handshake is refused, and
open boards keep polling /live.
"""

import os
from typing import Any

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

# Django is set up first: the routing below imports models through the apps.
django_application = get_asgi_application()

from channels.auth import AuthMiddlewareStack  # noqa: E402 — needs Django set up
from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402 — same
from channels.security.websocket import AllowedHostsOriginValidator  # noqa: E402 — same
from django.conf import settings  # noqa: E402 — same

from apps.boards.gateways import live_gateway  # noqa: E402 — same
from apps.boards.routing import websocket_urlpatterns  # noqa: E402 — same


async def refuse_websocket(scope: dict[str, Any], receive: Any, send: Any) -> None:
    """Without a channel layer: refuse the handshake (403) rather than fail
    with a 500 and a traceback for a page still trying to connect."""
    await receive()
    await send({"type": "websocket.close"})


# Any: raw ASGI callables (scope dict, receive/send coroutines).
routes: dict[str, Any] = {"http": django_application, "websocket": refuse_websocket}
if settings.CHANNEL_LAYERS:
    # Origin checked against ALLOWED_HOSTS: a page on another site cannot
    # open a socket with the person's session cookie.
    routes["websocket"] = live_gateway.refused_when_unreachable(
        AllowedHostsOriginValidator(AuthMiddlewareStack(URLRouter(websocket_urlpatterns)))
    )
application = ProtocolTypeRouter(routes)
