from typing import TYPE_CHECKING

import pytest
from django.conf import settings
from django.test import override_settings

from apps.tasks._attachment_helpers import PNG, attach, workspace_of
from apps.tasks.domain.exceptions import AttachmentNotFound, AttachmentsNotConfigured
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import open_attachment
from apps.workspaces.factories import WorkspaceFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


@pytest.mark.integration
@pytest.mark.django_db
class TestOpenAttachment:
    def test_opens_the_stored_bytes(self, task: "Task") -> None:
        stored = attach(task, "a.png", PNG)

        opened = open_attachment.execute(workspace_of(task), stored.id)

        with opened.file as file:
            assert (opened.attachment, file.read()) == (stored, PNG)

    def test_another_workspace_gets_not_found(self, task: "Task") -> None:
        stored = attach(task)

        with pytest.raises(AttachmentNotFound):
            open_attachment.execute(WorkspaceFactory.create().id, stored.id)

    def test_without_storage_it_says_so(self, task: "Task") -> None:
        stored = attach(task)
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without), pytest.raises(AttachmentsNotConfigured):
            open_attachment.execute(workspace_of(task), stored.id)
