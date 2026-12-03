"""K311: GET /files/<id>/<name> with a Range header, so a <video> or <audio>
can seek. One range per request, at most one piece (MAX_CHUNK_BYTES) read
from the storage, the download's security headers on every answer."""

import pytest
from django.contrib.auth.models import User
from django.http import HttpResponse, HttpResponseBase, StreamingHttpResponse
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.usecases import issue_workspace_token
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks._attachment_helpers import MP3, MP4
from apps.tasks.domain.attachments import MAX_CHUNK_BYTES, UI_MAX_BYTES, AttachmentInfo
from apps.tasks.domain.entities import TaskData
from apps.tasks.gateways import attachment_storage_gateway
from apps.tasks.usecases import add_attachment, create_task, remove_attachment
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def task_id(person: User) -> int:
    workspace_id = person.membership.workspace_id
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    column = list_columns.execute(workspace_id, board.id)[0]
    return create_task.execute(workspace_id, column.id, TaskData(title="Call"), actor=a_person()).id


def _attached(person: User, task_id: int, name: str, content: bytes) -> AttachmentInfo:
    return add_attachment.execute(
        person.membership.workspace_id,
        task_id,
        name,
        content,
        limit=UI_MAX_BYTES,
        actor=Actor.person(person.pk),
    )


def _get(client: Client, attachment: AttachmentInfo, **headers: str) -> HttpResponseBase:
    return client.get(attachment.path, headers=headers)


def _body(response: HttpResponseBase) -> bytes:
    if isinstance(response, StreamingHttpResponse):
        return response.getvalue()
    assert isinstance(response, HttpResponse)
    return response.content


def _assert_download_headers(response: HttpResponseBase) -> None:
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert response["Cache-Control"] == "private"


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    """Every ranged read of the storage, as (offset, length)."""
    seen: list[tuple[int, int]] = []
    real = attachment_storage_gateway.read_range

    def spy(key: str, offset: int, length: int) -> bytes:
        seen.append((offset, length))
        return real(key, offset, length)

    monkeypatch.setattr(attachment_storage_gateway, "read_range", spy)
    return seen


@pytest.mark.integration
@pytest.mark.django_db
class TestRange:
    def test_a_video_plays_in_place_and_says_it_takes_ranges(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "clip.mp4", MP4)
        client.force_login(person)

        response = _get(client, stored)

        assert response.status_code == 200
        assert _body(response) == MP4
        assert response["Content-Type"] == "video/mp4"
        assert response["Content-Disposition"].startswith('inline; filename="clip.mp4"')
        assert response["Accept-Ranges"] == "bytes"
        _assert_download_headers(response)

    def test_a_range_answers_206_with_those_bytes(
        self, client: Client, person: User, task_id: int, reads: list[tuple[int, int]]
    ) -> None:
        stored = _attached(person, task_id, "clip.mp4", MP4)
        client.force_login(person)

        response = _get(client, stored, Range="bytes=40-49")

        assert response.status_code == 206
        assert _body(response) == MP4[40:50]
        assert response["Content-Range"] == f"bytes 40-49/{len(MP4)}"
        assert response["Content-Length"] == "10"
        assert response["Accept-Ranges"] == "bytes"
        assert response["Content-Type"] == "video/mp4"
        assert response["Content-Disposition"].startswith("inline;")
        _assert_download_headers(response)
        assert reads == [(40, 10)]

    def test_the_last_bytes(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "song.mp3", MP3)
        client.force_login(person)

        response = _get(client, stored, Range="bytes=-5")

        assert (response.status_code, _body(response)) == (206, MP3[-5:])
        assert response["Content-Range"] == f"bytes {len(MP3) - 5}-{len(MP3) - 1}/{len(MP3)}"
        assert response["Content-Type"] == "audio/mpeg"

    def test_an_open_range_of_a_big_file_reads_one_piece_only(
        self, client: Client, person: User, task_id: int, reads: list[tuple[int, int]]
    ) -> None:
        content = MP4 + b"\x07" * (3 * MAX_CHUNK_BYTES)
        stored = _attached(person, task_id, "clip.mp4", content)
        client.force_login(person)

        response = _get(client, stored, Range="bytes=0-")

        assert response.status_code == 206
        assert _body(response) == content[:MAX_CHUNK_BYTES]
        assert response["Content-Range"] == f"bytes 0-{MAX_CHUNK_BYTES - 1}/{len(content)}"
        assert reads == [(0, MAX_CHUNK_BYTES)]

    def test_a_huge_range_reads_one_piece_only(
        self, client: Client, person: User, task_id: int, reads: list[tuple[int, int]]
    ) -> None:
        content = MP4 + b"\x07" * (2 * MAX_CHUNK_BYTES)
        stored = _attached(person, task_id, "clip.mp4", content)
        client.force_login(person)

        response = _get(client, stored, Range="bytes=100-999999999999999")

        assert response.status_code == 206
        assert len(_body(response)) == MAX_CHUNK_BYTES
        assert reads == [(100, MAX_CHUNK_BYTES)]

    @pytest.mark.parametrize(
        "header",
        [
            "bytes=99999-",
            "bytes=5-4",
            "bytes=0-1,5-9",
            "bytes=-0",
            "bytes=abc",
            "bytes=-1-2",
            "bytes=0-" + "9" * 5000,
        ],
    )
    def test_a_bad_range_is_416_and_reads_nothing(
        self,
        client: Client,
        person: User,
        task_id: int,
        reads: list[tuple[int, int]],
        header: str,
    ) -> None:
        stored = _attached(person, task_id, "clip.mp4", MP4)
        client.force_login(person)

        response = _get(client, stored, Range=header)

        assert response.status_code == 416
        assert response["Content-Range"] == f"bytes */{len(MP4)}"
        assert _body(response) == b""
        _assert_download_headers(response)
        assert reads == []

    @pytest.mark.parametrize(
        "headers", [{"Range": "items=0-1"}, {"Range": "bytes=0-1", "If-Range": '"x"'}]
    )
    def test_another_unit_or_an_if_range_gets_the_whole_file(
        self, client: Client, person: User, task_id: int, headers: dict[str, str]
    ) -> None:
        # RFC 9110: an unknown unit is ignored; If-Range with a validator we
        # never sent cannot match, so the whole file it is.
        stored = _attached(person, task_id, "clip.mp4", MP4)
        client.force_login(person)

        response = _get(client, stored, **headers)

        assert (response.status_code, _body(response)) == (200, MP4)

    def test_text_takes_a_range_too_and_still_downloads(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "build.log", b"0123456789")
        client.force_login(person)

        response = _get(client, stored, Range="bytes=2-3")

        assert (response.status_code, _body(response)) == (206, b"23")
        assert response["Content-Type"] == "text/plain; charset=utf-8"
        assert response["Content-Disposition"].startswith("attachment;")

    def test_a_bearer_token_gets_the_whole_file(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # Agents read pieces with get_attachment; /files by token stays whole.
        stored = _attached(person, task_id, "clip.mp4", MP4)
        token = issue_workspace_token.execute(
            person.membership.workspace_id, "CI", actor=Actor.person(person.pk)
        ).raw

        response = _get(client, stored, Range="bytes=0-1", Authorization=f"Bearer {token}")

        assert (response.status_code, _body(response)) == (200, MP4)
        assert "Accept-Ranges" not in response

    def test_another_workspaces_file_is_404_with_a_range(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "clip.mp4", MP4)
        client.force_login(MembershipFactory.create(workspace=WorkspaceFactory.create()).user)

        assert _get(client, stored, Range="bytes=0-1").status_code == 404

    def test_a_removed_file_is_404_with_a_range(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "clip.mp4", MP4)
        remove_attachment.execute(
            person.membership.workspace_id, stored.id, actor=Actor.person(person.pk)
        )
        client.force_login(person)

        assert _get(client, stored, Range="bytes=0-1").status_code == 404

    def test_without_a_session_a_range_goes_to_the_login(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "clip.mp4", MP4)

        response = _get(client, stored, Range="bytes=0-1")

        assert response.status_code == 302
        assert response["Location"].startswith("/login/?next=/files/")
