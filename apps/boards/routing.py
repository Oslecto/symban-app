from django.urls import path, re_path

from apps.boards import consumers

# The open board's WebSocket (K38), mounted by config/asgi.py only when a
# channel layer is configured. Any other path is refused at the handshake
# (403) instead of failing with a 500 and a traceback.
websocket_urlpatterns = [
    path("ws/b/<int:board_id>/", consumers.BoardConsumer.as_asgi()),
    re_path(r"", consumers.NoSuchSocket.as_asgi()),
]
