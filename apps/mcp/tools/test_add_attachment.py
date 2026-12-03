import base64
import hashlib
from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import update_task
from apps.mcp.tools.add_attachment import TOOL
from apps.mcp.tools.base import ToolError
from apps.tasks._activity_helpers import timeline
from apps.tasks._attachment_helpers import MP3, MP4, PNG, workspace_of
from apps.tasks.domain.attachments import MCP_MAX_BYTES, AttachmentInfo
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import list_attachments
from apps.workspaces.factories import MembershipFactory

if TYPE_CHECKING:
    from django.test import Client

    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _caller(task: "Task") -> FakeAgent:
    agent = AgentFactory.create(
        workspace_id=workspace_of(task), board=task.column.board, name="Coder"
    )
    return FakeAgent(id=agent.id, name="Coder", workspace_id=workspace_of(task))


def _arguments(task: "Task", content: bytes = PNG, **extra: object) -> dict[str, object]:
    encoded = base64.b64encode(content).decode()
    return {
        "task_id": task.id,
        "filename": "shot.png",
        "content_base64": encoded,
        "event_id": "a1",
        **extra,
    }


def _stored(task: "Task") -> list[AttachmentInfo]:
    return list_attachments.execute(workspace_of(task), task.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestAddAttachment:
    def test_attaches_the_decoded_file_as_the_calling_agent(self, task: "Task") -> None:
        coder = _caller(task)

        result = TOOL.handler(coder, _arguments(task))

        [stored] = _stored(task)
        assert result == {
            "attachment": {
                "id": str(stored.id),
                "task_id": task.id,
                "filename": "shot.png",
                "content_type": "image/png",
                "size": len(PNG),
                "sha256": hashlib.sha256(PNG).hexdigest(),
                "uploaded_by": {"kind": "agent", "id": coder.id, "name": "Coder"},
                "created_at": stored.created_at.isoformat(),
                "url": f"/files/{stored.id}/shot.png",
                "markdown": f"![shot.png](/files/{stored.id}/shot.png)",
            }
        }
        assert [kind for kind, *_ in timeline(task.id)] == ["attached"]

    def test_replay_add_attachment_with_the_same_event_id_attaches_once(self, task: "Task") -> None:
        coder = _caller(task)

        first = TOOL.handler(coder, _arguments(task))
        second = TOOL.handler(coder, _arguments(task))

        assert second == first
        assert len(_stored(task)) == 1
        assert second["attachment"]["markdown"] == _stored(task)[0].markdown

    def test_refuses_invalid_base64(self, task: "Task") -> None:
        with pytest.raises(ToolError, match=r"^content_base64 is not valid base64\.$"):
            TOOL.handler(_caller(task), {**_arguments(task), "content_base64": "not base64!"})

        assert _stored(task) == []

    def test_refuses_more_than_5_mb_before_decoding(self, task: "Task") -> None:
        too_big = "A" * ((MCP_MAX_BYTES // 3 + 1) * 4 + 4)

        with pytest.raises(ToolError, match=r"^File too large \(max 5 MB\)\.$"):
            TOOL.handler(_caller(task), {**_arguments(task), "content_base64": too_big})

    def test_refuses_one_byte_over_5_mb(self, task: "Task") -> None:
        with pytest.raises(ToolError, match=r"^File too large \(max 5 MB\)\.$"):
            TOOL.handler(
                _caller(task), _arguments(task, b"a" * (MCP_MAX_BYTES + 1), filename="a.log")
            )

    @pytest.mark.parametrize(
        ("filename", "content", "content_type"),
        [("clip.mp4", MP4, "video/mp4"), ("song.mp3", MP3, "audio/mpeg")],
    )
    def test_attaches_video_and_audio_by_their_bytes(
        self, task: "Task", filename: str, content: bytes, content_type: str
    ) -> None:
        # K311: the same use case as the UI, so no change to the tool.
        TOOL.handler(_caller(task), _arguments(task, content, filename=filename))

        [stored] = _stored(task)
        assert (stored.filename, stored.content_type, stored.size) == (
            filename,
            content_type,
            len(content),
        )

    @pytest.mark.parametrize("filename", ["page.html", "old.htm"])
    def test_attaches_html_by_its_name(self, task: "Task", filename: str) -> None:
        # K312: the same use case as the UI, so no new tool.
        html = b"<!DOCTYPE html><p>Report</p>"

        TOOL.handler(_caller(task), _arguments(task, html, filename=filename))

        [stored] = _stored(task)
        assert (stored.filename, stored.content_type) == (filename, "text/html; charset=utf-8")

    def test_refuses_svg(self, task: "Task") -> None:
        svg = b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"

        with pytest.raises(ToolError, match=r"^This file type is not allowed\."):
            TOOL.handler(_caller(task), _arguments(task, svg, filename="logo.svg"))

        assert _stored(task) == []

    def test_the_content_description_names_html(self) -> None:
        description = TOOL.input_schema["properties"]["content_base64"]["description"]

        assert "html" in description

    def test_refuses_a_file_named_mp4_without_its_signature(self, task: "Task") -> None:
        with pytest.raises(ToolError, match=r"^This file type is not allowed\."):
            TOOL.handler(_caller(task), _arguments(task, b"just text", filename="clip.mp4"))

        assert _stored(task) == []

    def test_refuses_html_named_as_an_image(self, task: "Task") -> None:
        html = b"<!DOCTYPE html><script>alert(1)</script>"

        with pytest.raises(ToolError, match=r"^This file type is not allowed\."):
            TOOL.handler(_caller(task), _arguments(task, html))

    def test_a_task_of_another_workspace_is_not_found(self, task: "Task") -> None:
        other = TaskFactory.create()

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            TOOL.handler(_caller(task), _arguments(other))

    def test_schema_requires_the_event_id(self) -> None:
        arguments = {"task_id": 1, "filename": "a", "content_base64": "QQ==", "as_agent": 1}

        with pytest.raises(InvalidArguments, match="'event_id' is required"):
            validate_arguments(TOOL.input_schema, arguments)


@pytest.mark.integration
@pytest.mark.django_db
class TestMarkdownShowsTheImage:
    """ADR-001 parity for K91: the `markdown` an agent gets back, written
    into a description with update_task, shows the image to people."""

    def test_the_returned_markdown_in_the_description_renders_an_img(
        self, client: "Client", task: "Task"
    ) -> None:
        coder = _caller(task)
        markdown = TOOL.handler(coder, _arguments(task))["attachment"]["markdown"]
        update_task.TOOL.handler(coder, {"task_id": task.id, "description": f"See {markdown}"})
        person = MembershipFactory.create(workspace_id=workspace_of(task)).user
        client.force_login(person)

        html = client.get(f"/t/{task.id}/", headers={"HX-Request": "true"}).content.decode()

        [stored] = _stored(task)
        assert f'<img src="/files/{stored.id}/shot.png" alt="shot.png" loading="lazy">' in html
        assert client.get(f"/files/{stored.id}/shot.png").status_code == 200

    def test_an_image_of_another_workspace_is_never_served(
        self, client: "Client", task: "Task"
    ) -> None:
        theirs = TOOL.handler(_caller(task), _arguments(task))["attachment"]
        mine = TaskFactory.create()
        update_task.TOOL.handler(
            _caller(mine), {"task_id": mine.id, "description": theirs["markdown"]}
        )
        client.force_login(MembershipFactory.create(workspace_id=workspace_of(mine)).user)

        response = client.get(theirs["url"])

        assert response.status_code == 404
        assert PNG not in response.content
