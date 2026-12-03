import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from apps.mcp.agent import McpSession
from apps.mcp.protocol import handle_message
from apps.mcp.tools.base import JSONObject
from apps.mcp.tools.registry import TOOLS
from apps.tasks._upload_link_helpers import PNG, Place, a_place
from apps.tasks.domain.upload_links import UPLOAD_LINK_TTL
from apps.tasks.usecases import upload_with_link

URL = re.compile(r"https://symban\.test/upload/([A-Za-z0-9_-]{43})")


@pytest.fixture
def place(db: None, attachments_storage: Path) -> Iterator[Place]:
    with override_settings(PUBLIC_BASE_URL="https://symban.test"):
        yield a_place()


def _call(place: Place, arguments: JSONObject) -> JSONObject:
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "create_upload_link",
            "arguments": {"event_id": "u1", "as_agent": place.actor.id, **arguments},
        },
    }
    response = handle_message(message, McpSession(place.auth), TOOLS)
    assert response is not None
    result: JSONObject = response["result"]
    return result


def _token(link: JSONObject) -> str:
    match = URL.fullmatch(link["url"])
    assert match is not None
    return match.group(1)


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateUploadLink:
    def test_returns_the_url_its_expiry_and_the_curl_to_run(self, place: Place) -> None:
        before = timezone.now()

        result = _call(place, {"task_id": place.task.id})

        link = result["structuredContent"]["upload_link"]
        assert not result["isError"]
        assert link["curl"] == f"curl -sS -F file=@<path> {link['url']}"
        expires_at = datetime.fromisoformat(link["expires_at"])
        assert before + UPLOAD_LINK_TTL <= expires_at <= timezone.now() + UPLOAD_LINK_TTL
        attached = upload_with_link.execute(_token(link), "shot.png", PNG)
        assert (attached.task_id, attached.uploaded_by.id) == (place.task.id, place.actor.id)

    def test_replay_create_upload_link_returns_the_same_url(self, place: Place) -> None:
        first = _call(place, {"task_id": place.task.id})

        again = _call(place, {"task_id": place.task.id})

        assert again == first

    def test_a_task_out_of_reach_is_not_found(self, place: Place) -> None:
        other = a_place()

        result = _call(place, {"task_id": other.task.id})

        assert result["isError"]
        assert result["content"][0]["text"] == "Task not found."

    def test_no_attachment_storage_is_a_tool_error(self, place: Place) -> None:
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages):
            result = _call(place, {"task_id": place.task.id})

        assert result["isError"]
        assert result["content"][0]["text"] == "Attachments are not configured on this server."
