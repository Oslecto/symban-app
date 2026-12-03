from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.exceptions import InvalidToken
from apps.agents.usecases import issue_workspace_token
from apps.tasks._attachment_helpers import PNG, attach, workspace_of
from apps.tasks.domain.exceptions import AttachmentNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import open_attachment_with_token
from apps.workspaces.factories import WorkspaceFactory, a_person

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _token(workspace_id: int) -> str:
    return issue_workspace_token.execute(workspace_id, "CI", actor=a_person()).raw


@pytest.mark.integration
@pytest.mark.django_db
class TestOpenAttachmentWithToken:
    def test_a_token_of_the_workspace_opens_it(self, task: "Task") -> None:
        stored = attach(task, "a.png", PNG)

        opened = open_attachment_with_token.execute(_token(workspace_of(task)), stored.id)

        with opened.file as file:
            assert (opened.attachment.id, file.read()) == (stored.id, PNG)

    def test_a_token_of_another_workspace_gets_not_found(self, task: "Task") -> None:
        stored = attach(task)

        with pytest.raises(AttachmentNotFound):
            open_attachment_with_token.execute(_token(WorkspaceFactory.create().id), stored.id)

    def test_an_unknown_token_is_refused(self, task: "Task") -> None:
        stored = attach(task)

        with pytest.raises(InvalidToken):
            open_attachment_with_token.execute("sym_not-a-real-token", stored.id)
