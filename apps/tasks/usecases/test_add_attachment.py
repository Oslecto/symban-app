from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from django.conf import settings
from django.test import override_settings

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.integrations.factories import IntegrationFactory
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks.domain.attachments import MCP_MAX_BYTES, UI_MAX_BYTES, sha256_hex
from apps.tasks.domain.exceptions import (
    AttachmentsNotConfigured,
    FileTooLarge,
    FileTypeNotAllowed,
    InvalidAttachmentName,
    TaskNotFound,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Attachment
from apps.tasks.usecases import add_attachment
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 32


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _workspace_id(task: "Task") -> int:
    return task.column.board.workspace_id


def _agent(task: "Task") -> Actor:
    agent = AgentFactory.create(
        workspace_id=_workspace_id(task), board=task.column.board, name="Coder", color="blue"
    )
    return Actor.agent(agent.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestAddAttachment:
    def test_stores_the_bytes_and_the_row_and_writes_the_timeline(
        self, task: "Task", attachments_storage: Path
    ) -> None:
        coder = _agent(task)

        info = add_attachment.execute(
            _workspace_id(task), task.id, "../shot.png", PNG, limit=MCP_MAX_BYTES, actor=coder
        )

        row = Attachment.objects.get()
        assert (row.pk, row.task_id, row.workspace_id, row.filename) == (
            info.id,
            task.id,
            _workspace_id(task),
            "shot.png",
        )
        assert (row.content_type, row.size, row.sha256, row.removed_at) == (
            "image/png",
            len(PNG),
            sha256_hex(PNG),
            None,
        )
        assert row.storage_key == f"ws/{_workspace_id(task)}/{info.id}"
        assert (attachments_storage / row.storage_key).read_bytes() == PNG
        assert (row.uploaded_by_kind, row.uploaded_by_agent_id) == ("agent", coder.id)
        assert timeline(task.id) == [
            ("attached", coder, "", {"attachment": {"id": str(info.id), "name": "shot.png"}})
        ]
        assert (info.filename, info.content_type, info.uploaded_by.name, info.removed) == (
            "shot.png",
            "image/png",
            "Coder",
            False,
        )
        assert info.path == f"/files/{info.id}/shot.png"

    def test_a_person_uploads_text_up_to_the_ui_limit(self, task: "Task") -> None:
        user = MembershipFactory.create(
            workspace_id=_workspace_id(task), user__first_name="Ana", user__last_name="Lima"
        ).user
        content = b"a" * UI_MAX_BYTES

        info = add_attachment.execute(
            _workspace_id(task),
            task.id,
            "big.log",
            content,
            limit=UI_MAX_BYTES,
            actor=Actor.person(user.pk),
        )

        assert (info.size, info.content_type, info.uploaded_by.name) == (
            UI_MAX_BYTES,
            "text/plain; charset=utf-8",
            "Ana Lima",
        )

    def test_each_upload_gets_its_own_random_id(self, task: "Task") -> None:
        coder = _agent(task)

        first = add_attachment.execute(
            _workspace_id(task), task.id, "a.png", PNG, limit=MCP_MAX_BYTES, actor=coder
        )
        second = add_attachment.execute(
            _workspace_id(task), task.id, "a.png", PNG, limit=MCP_MAX_BYTES, actor=coder
        )

        assert first.id != second.id
        assert (first.id.version, second.id.version) == (4, 4)

    def test_replay_add_attachment_with_the_same_event_id_stores_one(
        self, task: "Task", attachments_storage: Path
    ) -> None:
        coder = _agent(task)
        event = agent_event(coder.id, "attach-1")

        first = add_attachment.execute(
            _workspace_id(task),
            task.id,
            "a.png",
            PNG,
            limit=MCP_MAX_BYTES,
            actor=coder,
            event=event,
        )
        second = add_attachment.execute(
            _workspace_id(task),
            task.id,
            "a.png",
            PNG,
            limit=MCP_MAX_BYTES,
            actor=coder,
            event=event,
        )

        assert second == first
        assert Attachment.objects.count() == 1
        assert len(list(attachments_storage.rglob("*-*"))) == 1
        assert [kind for kind, *_ in timeline(task.id)] == ["attached"]

    def test_another_workspace_cannot_attach(self, task: "Task") -> None:
        other = WorkspaceFactory.create()
        coder = Actor.agent(AgentFactory.create(workspace=other).id)

        with pytest.raises(TaskNotFound):
            add_attachment.execute(
                other.id, task.id, "a.png", PNG, limit=MCP_MAX_BYTES, actor=coder
            )

        assert Attachment.objects.count() == 0

    def test_an_agent_of_another_board_cannot_attach(self, task: "Task") -> None:
        board = BoardFactory.create(workspace_id=_workspace_id(task))
        outsider = Actor.agent(
            AgentFactory.create(workspace_id=_workspace_id(task), board=board).id
        )

        with pytest.raises(ActingAgentOnAnotherBoard):
            add_attachment.execute(
                _workspace_id(task), task.id, "a.png", PNG, limit=MCP_MAX_BYTES, actor=outsider
            )

        assert (Attachment.objects.count(), activity_count()) == (0, 0)

    def test_refuses_html_renamed_to_png(self, task: "Task") -> None:
        with pytest.raises(FileTypeNotAllowed):
            add_attachment.execute(
                _workspace_id(task),
                task.id,
                "evil.png",
                b"<html><script>alert(1)</script>",
                limit=MCP_MAX_BYTES,
                actor=_agent(task),
            )

        assert Attachment.objects.count() == 0

    def test_refuses_a_file_over_the_limit(self, task: "Task", attachments_storage: Path) -> None:
        with pytest.raises(FileTooLarge, match="max 5 MB"):
            add_attachment.execute(
                _workspace_id(task),
                task.id,
                "big.log",
                b"a" * (MCP_MAX_BYTES + 1),
                limit=MCP_MAX_BYTES,
                actor=_agent(task),
            )

        assert (Attachment.objects.count(), attachments_storage.exists()) == (0, False)

    def test_an_email_integration_attaches_as_itself(
        self, task: "Task", attachments_storage: Path
    ) -> None:
        # K136.2: an email's files become its task's, uploaded by the
        # integration (never filed as a person or an agent).
        integration = IntegrationFactory.create(column=task.column, name="Alerts inbox")
        sender = Actor.integration(integration.pk)

        info = add_attachment.execute(
            _workspace_id(task), task.id, "a.png", PNG, limit=MCP_MAX_BYTES, actor=sender
        )

        row = Attachment.objects.get()
        assert (row.uploaded_by_kind, row.uploaded_by_integration_id) == (
            "integration",
            integration.pk,
        )
        assert (row.uploaded_by_person_id, row.uploaded_by_agent_id) == (None, None)
        assert (info.uploaded_by.kind, info.uploaded_by.name) == ("integration", "Alerts inbox")
        assert timeline(task.id) == [
            ("attached", sender, "", {"attachment": {"id": str(info.id), "name": "a.png"}})
        ]

    def test_refuses_a_name_with_nothing_left(self, task: "Task") -> None:
        with pytest.raises(InvalidAttachmentName):
            add_attachment.execute(
                _workspace_id(task), task.id, "../", PNG, limit=MCP_MAX_BYTES, actor=_agent(task)
            )

    def test_without_storage_nothing_is_written_and_the_event_can_be_retried(
        self, task: "Task"
    ) -> None:
        coder = _agent(task)
        event = agent_event(coder.id, "attach-1")
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without), pytest.raises(AttachmentsNotConfigured):
            add_attachment.execute(
                _workspace_id(task),
                task.id,
                "a.png",
                PNG,
                limit=MCP_MAX_BYTES,
                actor=coder,
                event=event,
            )

        assert (Attachment.objects.count(), activity_count()) == (0, 0)
        info = add_attachment.execute(
            _workspace_id(task),
            task.id,
            "a.png",
            PNG,
            limit=MCP_MAX_BYTES,
            actor=coder,
            event=event,
        )
        assert Attachment.objects.get().pk == info.id
