from uuid import uuid4

import pytest

from apps.agents.domain.actors import Actor
from apps.integrations.factories import IntegrationFactory
from apps.tasks.factories import AttachmentFactory, TaskFactory
from apps.tasks.gateways import attachment_gateway
from apps.tasks.models import Attachment
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestAttachmentGateway:
    def test_lock_finds_only_an_active_attachment_of_the_workspace(self) -> None:
        row = AttachmentFactory.create()

        assert attachment_gateway.lock(WorkspaceFactory.create().id, row.pk) is None
        locked = attachment_gateway.lock(row.workspace_id, row.pk)
        assert locked is not None and (locked.pk, locked.task.pk) == (row.pk, row.task_id)

    def test_a_removed_attachment_is_out_of_reach_but_still_readable_by_id(self) -> None:
        row = AttachmentFactory.create()

        attachment_gateway.mark_removed(row.pk)

        assert Attachment.objects.get(pk=row.pk).removed_at is not None
        assert attachment_gateway.lock(row.workspace_id, row.pk) is None
        assert attachment_gateway.find(row.workspace_id, row.pk) is None
        assert attachment_gateway.list_for_task(row.task_id) == []
        assert attachment_gateway.get(row.pk).pk == row.pk


@pytest.mark.integration
@pytest.mark.django_db
def test_create_files_an_integration_as_one() -> None:
    # Never as a person or an agent of the same id (K134.2 review).
    task = TaskFactory.create()
    integration = IntegrationFactory.create(column=task.column)

    row = attachment_gateway.create(
        uuid4(),
        task_id=task.pk,
        workspace_id=task.board.workspace_id,
        filename="a.txt",
        content_type="text/plain",
        size=1,
        sha256="0" * 64,
        storage_key="k",
        uploaded_by=Actor.integration(integration.pk),
    )

    stored = Attachment.objects.get(pk=row.pk)
    assert (stored.uploaded_by_kind, stored.uploaded_by_integration_id) == (
        "integration",
        integration.pk,
    )
    assert (stored.uploaded_by_person_id, stored.uploaded_by_agent_id) == (None, None)
    assert attachment_gateway.get(row.pk).uploaded_by_integration == integration
