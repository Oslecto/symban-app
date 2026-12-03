"""K434: POST /upload/<token>, where an agent's shell sends the file an
upload link (create_upload_link) is for. Authenticated by the link alone:
no session, no CSRF token, no Bearer."""

from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.utils import timezone

from apps.boards.models import Board
from apps.tasks._upload_link_helpers import PNG, Place, a_place
from apps.tasks.domain.attachments import MCP_MAX_BYTES
from apps.tasks.models import Attachment, UploadLink
from apps.tasks.usecases import create_upload_link

BAD_TYPE = (
    "This file type is not allowed. Allowed: PNG, JPEG, GIF, WebP, PDF, ZIP, MP4, M4A, WebM,"
    " MP3, OGG, WAV, UTF-8 HTML named .html or .htm, and UTF-8 text named .txt, .log, .csv,"
    " .json or .md."
)


@pytest.fixture
def place(db: None, attachments_storage: Path) -> Place:
    return a_place()


@pytest.fixture
def agent_shell() -> Client:
    """What curl is to the server: no session, and CSRF checked."""
    return Client(enforce_csrf_checks=True)


def _url(place: Place) -> str:
    link = create_upload_link.execute(
        place.auth, place.task.id, actor=place.actor, event=place.event()
    )
    return link.path


def _file(content: bytes = PNG, name: str = "shot.png") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="application/octet-stream")


@pytest.mark.integration
@pytest.mark.django_db
class TestUploadView:
    def test_attaches_the_file_and_answers_201_with_it(
        self, place: Place, agent_shell: Client
    ) -> None:
        response = agent_shell.post(_url(place), {"file": _file()})

        stored = Attachment.objects.get()
        assert response.status_code == 201
        assert response.json() == {
            "attachment": {
                "id": str(stored.pk),
                "task_id": place.task.id,
                "filename": "shot.png",
                "content_type": "image/png",
                "size": len(PNG),
                "sha256": stored.sha256,
                "url": f"/files/{stored.pk}/shot.png",
                "markdown": f"![shot.png](/files/{stored.pk}/shot.png)",
            }
        }
        assert stored.uploaded_by_agent_id == place.actor.id

    def test_idempotent_a_second_upload_is_409_and_creates_nothing(
        self, place: Place, agent_shell: Client
    ) -> None:
        url = _url(place)
        agent_shell.post(url, {"file": _file()})

        response = agent_shell.post(url, {"file": _file()})

        assert response.status_code == 409
        assert response.json() == {
            "error": "This upload link was already used. Ask for a new one with create_upload_link."
        }
        assert Attachment.objects.count() == 1

    def test_an_expired_link_is_410(self, place: Place, agent_shell: Client) -> None:
        url = _url(place)
        UploadLink.objects.update(expires_at=timezone.now() - timedelta(seconds=1))

        response = agent_shell.post(url, {"file": _file()})

        assert response.status_code == 410
        assert response.json() == {
            "error": "This upload link expired. Ask for a new one with create_upload_link."
        }
        assert not Attachment.objects.exists()

    def test_an_unknown_link_is_404(self, place: Place, agent_shell: Client) -> None:
        _url(place)

        response = agent_shell.post("/upload/" + "A" * 43, {"file": _file()})

        assert response.status_code == 404
        assert response.json() == {"error": "Upload link not found."}

    def test_a_task_out_of_reach_is_404(self, place: Place, agent_shell: Client) -> None:
        url = _url(place)
        Board.objects.filter(pk=place.task.board_id).update(visibility="private")

        response = agent_shell.post(url, {"file": _file()})

        assert response.status_code == 404
        assert response.json() == {"error": "Task not found."}
        assert not Attachment.objects.exists()

    def test_an_archived_board_is_409(self, place: Place, agent_shell: Client) -> None:
        url = _url(place)
        Board.objects.filter(pk=place.task.board_id).update(archived_at=timezone.now())

        response = agent_shell.post(url, {"file": _file()})

        assert response.status_code == 409
        assert "archived" in response.json()["error"]
        assert not Attachment.objects.exists()

    def test_a_file_over_the_limit_is_413_and_never_read(
        self, place: Place, agent_shell: Client
    ) -> None:
        response = agent_shell.post(_url(place), {"file": _file(PNG + b"\x00" * MCP_MAX_BYTES)})

        assert response.status_code == 413
        assert response.json() == {"error": "File too large (max 5 MB)."}
        assert not Attachment.objects.exists()
        assert UploadLink.objects.get().used_at is None

    def test_a_declared_body_over_the_limit_is_413(self, place: Place, agent_shell: Client) -> None:
        response = agent_shell.post(
            _url(place),
            b"",
            content_type="multipart/form-data; boundary=x",
            CONTENT_LENGTH=str(MCP_MAX_BYTES + 128 * 1024),
        )

        assert response.status_code == 413
        assert response.json() == {"error": "File too large (max 5 MB)."}

    def test_a_type_not_allowed_is_415(self, place: Place, agent_shell: Client) -> None:
        response = agent_shell.post(_url(place), {"file": _file(b"<svg/>", "x.svg")})

        assert response.status_code == 415
        assert response.json() == {"error": BAD_TYPE}
        assert UploadLink.objects.get().used_at is None

    def test_no_file_field_is_400_with_the_command(self, place: Place, agent_shell: Client) -> None:
        response = agent_shell.post(_url(place), {"other": _file()})

        assert response.status_code == 400
        assert response.json() == {
            "error": "Send the file as the form field 'file': curl -F file=@<path> <url>."
        }

    def test_get_is_405(self, place: Place, agent_shell: Client) -> None:
        assert agent_shell.get(_url(place)).status_code == 405

    def test_no_storage_is_503(self, place: Place, agent_shell: Client) -> None:
        url = _url(place)
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages):
            response = agent_shell.post(url, {"file": _file()})

        assert response.status_code == 503
        assert response.json() == {"error": "Attachments are not configured on this server."}
