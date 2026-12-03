from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone

from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard, AgentArchived
from apps.agents.models import Agent
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.exceptions import BoardArchived
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.models import Board
from apps.tasks._activity_helpers import timeline
from apps.tasks._upload_link_helpers import PNG, Place, a_place
from apps.tasks.domain.attachments import MCP_MAX_BYTES, sha256_hex
from apps.tasks.domain.exceptions import (
    FileTooLarge,
    FileTypeNotAllowed,
    TaskNotFound,
    UploadLinkExpired,
    UploadLinkNotFound,
    UploadLinkUsed,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Attachment, Task, UploadLink
from apps.tasks.usecases import create_upload_link, upload_with_link


@pytest.fixture
def place(db: None, attachments_storage: Path) -> Place:
    return a_place()


def _token(place: Place, event_id: str = "evt-1") -> str:
    link = create_upload_link.execute(
        place.auth, place.task.id, actor=place.actor, event=place.event(event_id)
    )
    return link.token


@pytest.mark.integration
@pytest.mark.django_db
class TestUploadWithLink:
    def test_attaches_the_file_as_the_agent_and_spends_the_link(
        self, place: Place, attachments_storage: Path
    ) -> None:
        token = _token(place)

        info = upload_with_link.execute(token, "shot.png", PNG)

        row = Attachment.objects.get()
        assert (row.pk, row.task_id, row.filename, row.content_type) == (
            info.id,
            place.task.id,
            "shot.png",
            "image/png",
        )
        assert (row.sha256, row.uploaded_by_kind, row.uploaded_by_agent_id) == (
            sha256_hex(PNG),
            "agent",
            place.actor.id,
        )
        assert (attachments_storage / row.storage_key).read_bytes() == PNG
        link = UploadLink.objects.get()
        assert link.used_at is not None
        assert link.attachment_id == info.id

    def test_the_timeline_entry_names_the_credential_as_the_mcp_call_would(
        self, place: Place
    ) -> None:
        info = upload_with_link.execute(_token(place), "shot.png", PNG)

        credential = {"kind": "oauth", "id": place.auth.credential_id}
        assert timeline(place.task.id) == [
            (
                "attached",
                place.actor,
                "",
                {
                    "attachment": {"id": str(info.id), "name": "shot.png"},
                    "source": "mcp",
                    "credential": credential,
                },
            )
        ]

    def test_idempotent_a_second_upload_creates_nothing(self, place: Place) -> None:
        token = _token(place)
        upload_with_link.execute(token, "shot.png", PNG)

        with pytest.raises(UploadLinkUsed):
            upload_with_link.execute(token, "other.png", PNG)

        assert Attachment.objects.count() == 1
        assert len(timeline(place.task.id)) == 1

    def test_an_expired_link_is_refused(self, place: Place) -> None:
        token = _token(place)
        UploadLink.objects.update(expires_at=timezone.now() - timedelta(seconds=1))

        with pytest.raises(UploadLinkExpired):
            upload_with_link.execute(token, "shot.png", PNG)

        assert not Attachment.objects.exists()
        assert UploadLink.objects.get().used_at is None

    @pytest.mark.parametrize("token", ["", "nope", "A" * 43])
    def test_an_unknown_token_is_not_found(self, place: Place, token: str) -> None:
        _token(place)

        with pytest.raises(UploadLinkNotFound):
            upload_with_link.execute(token, "shot.png", PNG)

        assert not Attachment.objects.exists()

    def test_a_link_lands_only_on_its_own_task(self, place: Place) -> None:
        other = TaskFactory.create(column=place.task.column)

        upload_with_link.execute(_token(place), "shot.png", PNG)

        assert Attachment.objects.get().task_id == place.task.id
        assert not Attachment.objects.filter(task=other).exists()

    def test_a_file_too_large_is_refused_and_the_link_still_works(self, place: Place) -> None:
        token = _token(place)

        with pytest.raises(FileTooLarge):
            upload_with_link.execute(token, "big.png", PNG + b"\x00" * MCP_MAX_BYTES)

        assert not Attachment.objects.exists()
        assert UploadLink.objects.get().used_at is None
        upload_with_link.execute(token, "shot.png", PNG)
        assert Attachment.objects.count() == 1

    def test_a_type_not_allowed_is_refused_and_the_link_still_works(self, place: Place) -> None:
        token = _token(place)

        with pytest.raises(FileTypeNotAllowed):
            upload_with_link.execute(token, "x.svg", b"<svg onload=alert(1)>")

        assert not Attachment.objects.exists()
        assert UploadLink.objects.get().used_at is None

    def test_a_task_moved_out_of_reach_is_refused(
        self, db: None, attachments_storage: Path
    ) -> None:
        place = a_place(BoardVisibility.WORKSPACE)
        token = _token(place)
        Board.objects.filter(pk=place.task.board_id).update(visibility=BoardVisibility.PRIVATE)

        with pytest.raises(TaskNotFound):
            upload_with_link.execute(token, "shot.png", PNG)

        assert not Attachment.objects.exists()
        assert UploadLink.objects.get().used_at is None

    def test_a_task_moved_to_another_board_is_refused(self, place: Place) -> None:
        token = _token(place)
        board = BoardFactory.create(workspace_id=place.workspace_id)
        column = ColumnFactory.create(board=board)
        Task.objects.filter(pk=place.task.pk).update(column=column, board=board)

        with pytest.raises(ActingAgentOnAnotherBoard):
            upload_with_link.execute(token, "shot.png", PNG)

        assert not Attachment.objects.exists()

    def test_an_archived_board_is_refused(self, place: Place) -> None:
        token = _token(place)
        Board.objects.filter(pk=place.task.board_id).update(archived_at=timezone.now())

        with pytest.raises(BoardArchived):
            upload_with_link.execute(token, "shot.png", PNG)

        assert not Attachment.objects.exists()

    def test_an_archived_agent_is_refused(self, place: Place) -> None:
        token = _token(place)
        Agent.objects.filter(pk=place.actor.id).update(archived_at=timezone.now())

        with pytest.raises(AgentArchived):
            upload_with_link.execute(token, "shot.png", PNG)

        assert not Attachment.objects.exists()
