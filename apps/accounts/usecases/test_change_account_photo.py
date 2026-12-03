from uuid import UUID

import pytest
from django.conf import settings
from django.test import override_settings
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.accounts._photo_helpers import is_square_webp, png
from apps.accounts.usecases import account_photo, change_account_photo
from apps.agents.domain.exceptions import AvatarNotFound, AvatarsNotConfigured, UnreadableImage
from apps.agents.gateways import avatar_storage_gateway
from apps.workspaces.factories import MembershipFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


def _stored(image_id: UUID) -> bytes:
    with avatar_storage_gateway.open_file(image_id) as file:
        return file.read()


class TestChangeAccountPhoto:
    def test_stores_the_processed_image_and_sets_it_on_the_membership(self) -> None:
        member = MembershipFactory.create()

        image_id = change_account_photo.execute(member.workspace_id, member.user_id, png())

        assert account_photo.execute(member.user_id).image_id == image_id
        assert is_square_webp(_stored(image_id))

    def test_replacing_deletes_the_old_file_after_the_commit(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        member = MembershipFactory.create()
        first = change_account_photo.execute(member.workspace_id, member.user_id, png())

        with django_capture_on_commit_callbacks(execute=True):
            second = change_account_photo.execute(member.workspace_id, member.user_id, png())

        assert second != first
        assert account_photo.execute(member.user_id).image_id == second
        assert is_square_webp(_stored(second))
        with pytest.raises(AvatarNotFound):
            _stored(first)

    def test_changes_only_that_persons_photo(self) -> None:
        ana = MembershipFactory.create()
        bia = MembershipFactory.create(workspace=ana.workspace)
        bias = change_account_photo.execute(bia.workspace_id, bia.user_id, png())

        change_account_photo.execute(ana.workspace_id, ana.user_id, png())

        assert account_photo.execute(bia.user_id).image_id == bias

    def test_an_invalid_file_is_refused_and_nothing_changes(self) -> None:
        member = MembershipFactory.create()
        first = change_account_photo.execute(member.workspace_id, member.user_id, png())

        with pytest.raises(UnreadableImage):
            change_account_photo.execute(member.workspace_id, member.user_id, b"\x89PNG broken")

        assert account_photo.execute(member.user_id).image_id == first
        assert is_square_webp(_stored(first))

    def test_without_storage_it_is_refused(self) -> None:
        member = MembershipFactory.create()
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages), pytest.raises(AvatarsNotConfigured):
            change_account_photo.execute(member.workspace_id, member.user_id, png())

        assert account_photo.execute(member.user_id).image_id is None

    def test_idempotent_replay_keeps_one_photo_and_one_file(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        # A resubmitted form (double click, browser retry) mirrors the final
        # state: the last upload is the photo, the earlier file is gone.
        member = MembershipFactory.create()

        with django_capture_on_commit_callbacks(execute=True):
            first = change_account_photo.execute(member.workspace_id, member.user_id, png())
            second = change_account_photo.execute(member.workspace_id, member.user_id, png())

        assert account_photo.execute(member.user_id).image_id == second
        assert is_square_webp(_stored(second))
        with pytest.raises(AvatarNotFound):
            _stored(first)
