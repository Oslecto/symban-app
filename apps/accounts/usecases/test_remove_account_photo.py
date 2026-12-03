from uuid import UUID

import pytest
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.accounts._photo_helpers import png
from apps.accounts.usecases import account_photo, change_account_photo, remove_account_photo
from apps.agents.domain.exceptions import AvatarNotFound
from apps.agents.gateways import avatar_storage_gateway
from apps.workspaces.factories import MembershipFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def _exists(image_id: UUID) -> bool:
    try:
        avatar_storage_gateway.open_file(image_id).close()
    except AvatarNotFound:
        return False
    return True


class TestRemoveAccountPhoto:
    def test_clears_the_photo_and_deletes_its_file_after_the_commit(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        member = MembershipFactory.create()
        image_id = change_account_photo.execute(member.workspace_id, member.user_id, png())

        with django_capture_on_commit_callbacks(execute=True):
            remove_account_photo.execute(member.workspace_id, member.user_id)

        assert account_photo.execute(member.user_id).image_id is None
        assert not _exists(image_id)

    def test_removes_only_that_persons_photo(self) -> None:
        ana = MembershipFactory.create()
        bia = MembershipFactory.create(workspace=ana.workspace)
        bias = change_account_photo.execute(bia.workspace_id, bia.user_id, png())

        remove_account_photo.execute(ana.workspace_id, ana.user_id)

        assert account_photo.execute(bia.user_id).image_id == bias
        assert _exists(bias)

    def test_idempotent_removing_twice_is_removing_once(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        member = MembershipFactory.create()
        change_account_photo.execute(member.workspace_id, member.user_id, png())

        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            remove_account_photo.execute(member.workspace_id, member.user_id)
            remove_account_photo.execute(member.workspace_id, member.user_id)

        assert account_photo.execute(member.user_id).image_id is None
        assert len(callbacks) == 1
