import base64
import hashlib

import pytest

from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.get_attachment import TOOL
from apps.tasks._attachment_helpers import MP4, PNG, attach, workspace_of
from apps.tasks.domain.attachments import MAX_CHUNK_BYTES
from apps.tasks.factories import TaskFactory
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestGetAttachment:
    def test_returns_a_small_file_with_its_bytes(self) -> None:
        task = TaskFactory.create()
        stored = attach(task, "a.png", PNG)

        result = TOOL.handler(
            FakeAgent(workspace_id=workspace_of(task)), {"attachment_id": str(stored.id)}
        )

        attachment = result["attachment"]
        assert (attachment["id"], attachment["content_type"], attachment["markdown"]) == (
            str(stored.id),
            "image/png",
            f"![a.png](/files/{stored.id}/a.png)",
        )
        assert base64.b64decode(attachment["content_base64"]) == PNG

    def test_returns_a_videos_bytes_unchanged(self) -> None:
        # K311: a new type, the same tool.
        task = TaskFactory.create()
        stored = attach(task, "clip.mp4", MP4)

        result = TOOL.handler(
            FakeAgent(workspace_id=workspace_of(task)), {"attachment_id": str(stored.id)}
        )

        attachment = result["attachment"]
        assert attachment["content_type"] == "video/mp4"
        assert base64.b64decode(attachment["content_base64"]) == MP4

    def test_a_small_file_comes_whole_in_one_piece(self) -> None:
        task = TaskFactory.create()
        stored = attach(task, "a.png", PNG)

        result = TOOL.handler(
            FakeAgent(workspace_id=workspace_of(task)), {"attachment_id": str(stored.id)}
        )

        attachment = result["attachment"]
        piece = (
            attachment["offset"],
            attachment["length"],
            attachment["has_more"],
            attachment["next_offset"],
        )
        assert piece == (0, len(PNG), False, None)

    def test_a_file_over_1_mb_without_offset_comes_as_its_first_piece(self) -> None:
        # Approval #145 (A): the first 1 MB and where to continue, not null.
        task = TaskFactory.create()
        stored = attach(task, "big.log", b"a" * MAX_CHUNK_BYTES + b"b")

        result = TOOL.handler(
            FakeAgent(workspace_id=workspace_of(task)), {"attachment_id": str(stored.id)}
        )

        attachment = result["attachment"]
        assert base64.b64decode(attachment["content_base64"]) == b"a" * MAX_CHUNK_BYTES
        assert (attachment["size"], attachment["has_more"], attachment["next_offset"]) == (
            MAX_CHUNK_BYTES + 1,
            True,
            MAX_CHUNK_BYTES,
        )

    def test_a_3_5_mb_file_is_read_whole_through_the_tool_alone(self) -> None:
        task = TaskFactory.create()
        content = b"PK\x03\x04" + bytes(range(256)) * (7 * MAX_CHUNK_BYTES // 512)
        stored = attach(task, "proto.zip", content)
        agent = FakeAgent(workspace_id=workspace_of(task))
        pieces, arguments = [], {"attachment_id": str(stored.id)}
        for _ in range(5):  # bounded: a reader that never reaches the end fails, not hangs
            attachment = TOOL.handler(agent, arguments)["attachment"]
            pieces.append(base64.b64decode(attachment["content_base64"]))
            if not attachment["has_more"]:
                break
            arguments = {"attachment_id": str(stored.id), "offset": attachment["next_offset"]}

        joined = b"".join(pieces)
        assert (len(pieces), len(joined)) == (4, len(content))
        assert hashlib.sha256(joined).hexdigest() == attachment["sha256"]

    def test_reads_the_piece_asked(self) -> None:
        task = TaskFactory.create()
        stored = attach(task, "a.txt", b"0123456789")

        attachment = TOOL.handler(
            FakeAgent(workspace_id=workspace_of(task)),
            {"attachment_id": str(stored.id), "offset": 3, "length": 4},
        )["attachment"]

        assert (base64.b64decode(attachment["content_base64"]), attachment["length"]) == (
            b"3456",
            4,
        )
        assert (attachment["has_more"], attachment["next_offset"]) == (True, 7)

    def test_an_offset_past_the_end_is_an_input_error(self) -> None:
        task = TaskFactory.create()
        stored = attach(task, "a.txt", b"0123456789")

        with pytest.raises(
            ToolError, match=r"^offset 10 is past the end of the attachment \(10 bytes\)\.$"
        ):
            TOOL.handler(
                FakeAgent(workspace_id=workspace_of(task)),
                {"attachment_id": str(stored.id), "offset": 10},
            )

    def test_exactly_1_mb_comes_inline(self) -> None:
        task = TaskFactory.create()
        stored = attach(task, "edge.log", b"a" * MAX_CHUNK_BYTES)

        result = TOOL.handler(
            FakeAgent(workspace_id=workspace_of(task)), {"attachment_id": str(stored.id)}
        )

        assert len(base64.b64decode(result["attachment"]["content_base64"])) == MAX_CHUNK_BYTES

    def test_another_workspace_gets_not_found(self) -> None:
        stored = attach(TaskFactory.create())
        outsider = FakeAgent(workspace_id=WorkspaceFactory.create().id)

        with pytest.raises(ToolError, match=r"^Attachment not found\.$"):
            TOOL.handler(outsider, {"attachment_id": str(stored.id)})

    def test_a_malformed_id_is_not_found(self) -> None:
        with pytest.raises(ToolError, match=r"^Attachment not found\.$"):
            TOOL.handler(FakeAgent(), {"attachment_id": "../../etc/passwd"})


@pytest.mark.unit
class TestGetAttachmentArguments:
    ID = "1b4e28ba-2fa1-41d2-883f-0016d3cca427"

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"offset": -1}, r"^'offset' must be at least 0\.$"),
            ({"length": 0}, r"^'length' must be at least 1\.$"),
            ({"length": MAX_CHUNK_BYTES + 1}, r"^'length' must be at most 1048576\.$"),
        ],
    )
    def test_a_range_outside_the_limits_is_refused(
        self, arguments: dict[str, int], message: str
    ) -> None:
        with pytest.raises(InvalidArguments, match=message):
            validate_arguments(TOOL.input_schema, {"attachment_id": self.ID, **arguments})

    def test_a_range_within_the_limits_is_accepted(self) -> None:
        arguments = {"attachment_id": self.ID, "offset": 0, "length": MAX_CHUNK_BYTES}

        assert validate_arguments(TOOL.input_schema, arguments) == arguments
