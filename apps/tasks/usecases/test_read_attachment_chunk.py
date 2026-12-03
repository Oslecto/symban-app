import hashlib
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from django.conf import settings
from django.test import override_settings

from apps.tasks._attachment_helpers import attach, board_agent, workspace_of
from apps.tasks.domain.attachments import MAX_CHUNK_BYTES
from apps.tasks.domain.exceptions import (
    AttachmentNotFound,
    AttachmentRangeOutOfBounds,
    AttachmentsNotConfigured,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import read_attachment_chunk, remove_attachment
from apps.workspaces.factories import WorkspaceFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task

TEN = b"0123456789"


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


@pytest.mark.integration
@pytest.mark.django_db
class TestReadAttachmentChunk:
    def test_reads_a_piece_from_the_middle(self, task: "Task") -> None:
        stored = attach(task, "a.txt", TEN)

        chunk = read_attachment_chunk.execute(workspace_of(task), stored.id, offset=3, length=4)

        assert (chunk.attachment, chunk.offset, chunk.data, chunk.has_more, chunk.next_offset) == (
            stored,
            3,
            b"3456",
            True,
            7,
        )

    def test_the_last_piece_is_cut_at_the_end(self, task: "Task") -> None:
        stored = attach(task, "a.txt", TEN)

        chunk = read_attachment_chunk.execute(workspace_of(task), stored.id, offset=8, length=4)

        assert (chunk.data, chunk.has_more, chunk.next_offset) == (b"89", False, None)

    def test_a_file_of_exactly_1_mb_is_one_piece(self, task: "Task") -> None:
        content = b"a" * MAX_CHUNK_BYTES
        stored = attach(task, "edge.log", content)

        chunk = read_attachment_chunk.execute(
            workspace_of(task), stored.id, offset=0, length=MAX_CHUNK_BYTES
        )

        assert (chunk.data == content, chunk.has_more, chunk.next_offset) == (True, False, None)

    def test_the_pieces_join_into_the_file(self, task: "Task") -> None:
        # A 3.5 MB zip (a type the upload accepts), every byte value inside.
        content = b"PK\x03\x04" + bytes(range(256)) * (7 * MAX_CHUNK_BYTES // 512)
        stored = attach(task, "proto.zip", content)
        pieces: list[bytes] = []
        offset = 0
        for _ in range(5):  # bounded: a reader that never reaches the end fails, not hangs
            chunk = read_attachment_chunk.execute(
                workspace_of(task), stored.id, offset=offset, length=MAX_CHUNK_BYTES
            )
            pieces.append(chunk.data)
            if chunk.next_offset is None:
                break
            offset = chunk.next_offset

        joined = b"".join(pieces)
        assert (len(pieces), hashlib.sha256(joined).hexdigest()) == (4, stored.sha256)

    def test_an_empty_file_reads_without_asking_the_storage(self, task: "Task") -> None:
        stored = attach(task, "empty.txt", b"")

        with patch(
            "apps.tasks.gateways.attachment_storage_gateway.read_range",
            side_effect=AssertionError("an empty range is not a valid S3 Range"),
        ):
            chunk = read_attachment_chunk.execute(
                workspace_of(task), stored.id, offset=0, length=MAX_CHUNK_BYTES
            )

        assert (chunk.data, chunk.has_more, chunk.next_offset) == (b"", False, None)

    def test_an_offset_past_the_end_is_refused(self, task: "Task") -> None:
        stored = attach(task, "a.txt", TEN)

        with pytest.raises(AttachmentRangeOutOfBounds, match=r"^offset 10 is past"):
            read_attachment_chunk.execute(workspace_of(task), stored.id, offset=10, length=1)

    def test_another_workspace_gets_not_found(self, task: "Task") -> None:
        stored = attach(task, "a.txt", TEN)

        with pytest.raises(AttachmentNotFound):
            read_attachment_chunk.execute(
                WorkspaceFactory.create().id, stored.id, offset=0, length=1
            )

    def test_a_removed_attachment_gets_not_found(self, task: "Task") -> None:
        stored = attach(task, "a.txt", TEN)
        remove_attachment.execute(workspace_of(task), stored.id, actor=board_agent(task))

        with pytest.raises(AttachmentNotFound):
            read_attachment_chunk.execute(workspace_of(task), stored.id, offset=0, length=1)

    def test_without_storage_it_says_so(self, task: "Task") -> None:
        stored = attach(task, "a.txt", TEN)
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without), pytest.raises(AttachmentsNotConfigured):
            read_attachment_chunk.execute(workspace_of(task), stored.id, offset=0, length=1)
