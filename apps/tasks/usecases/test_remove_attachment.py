from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.tasks._activity_helpers import timeline
from apps.tasks._attachment_helpers import attach, board_agent, workspace_of
from apps.tasks.domain.exceptions import AttachmentNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Attachment
from apps.tasks.usecases import remove_attachment
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _removed(info_id: UUID) -> bool:
    return Attachment.objects.get(pk=info_id).removed_at is not None


@pytest.mark.integration
@pytest.mark.django_db
class TestRemoveAttachment:
    def test_removes_it_logically_and_writes_the_timeline(
        self, task: "Task", attachments_storage: Path
    ) -> None:
        user = MembershipFactory.create(workspace_id=workspace_of(task)).user
        ana = Actor.person(user.pk)
        stored = attach(task, "log.txt", b"hello", actor=ana)

        removed = remove_attachment.execute(workspace_of(task), stored.id, actor=ana)

        assert (removed.id, removed.removed, _removed(stored.id)) == (stored.id, True, True)
        row = Attachment.objects.get(pk=stored.id)
        assert (attachments_storage / row.storage_key).read_bytes() == b"hello"
        assert timeline(task.id)[-1] == (
            "attachment_removed",
            ana,
            "",
            {"attachment": {"id": str(stored.id), "name": "log.txt"}},
        )

    def test_replay_with_the_same_event_id_removes_once(self, task: "Task") -> None:
        coder = board_agent(task)
        stored = attach(task, actor=coder)
        event = agent_event(coder.id, "remove-1")

        first = remove_attachment.execute(workspace_of(task), stored.id, actor=coder, event=event)
        second = remove_attachment.execute(workspace_of(task), stored.id, actor=coder, event=event)

        assert second == first
        assert [kind for kind, *_ in timeline(task.id)] == ["attached", "attachment_removed"]

    def test_removing_again_without_the_event_is_not_found(self, task: "Task") -> None:
        coder = board_agent(task)
        stored = attach(task, actor=coder)
        remove_attachment.execute(workspace_of(task), stored.id, actor=coder)

        with pytest.raises(AttachmentNotFound):
            remove_attachment.execute(workspace_of(task), stored.id, actor=coder)

        assert [kind for kind, *_ in timeline(task.id)] == ["attached", "attachment_removed"]

    def test_another_workspace_gets_not_found(self, task: "Task") -> None:
        stored = attach(task)
        other = WorkspaceFactory.create()
        outsider = Actor.agent(AgentFactory.create(workspace=other).id)

        with pytest.raises(AttachmentNotFound):
            remove_attachment.execute(other.id, stored.id, actor=outsider)

        assert not _removed(stored.id)

    def test_an_agent_of_another_board_cannot_remove(self, task: "Task") -> None:
        stored = attach(task)
        board = BoardFactory.create(workspace_id=workspace_of(task))
        outsider = Actor.agent(AgentFactory.create(workspace_id=workspace_of(task), board=board).id)

        with pytest.raises(ActingAgentOnAnotherBoard):
            remove_attachment.execute(workspace_of(task), stored.id, actor=outsider)

        assert not _removed(stored.id)
