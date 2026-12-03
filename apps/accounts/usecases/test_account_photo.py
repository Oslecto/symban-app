from uuid import UUID

import pytest
from django.conf import settings
from django.test import override_settings

from apps.accounts.domain.photos import AccountPhoto
from apps.accounts.usecases import account_photo
from apps.workspaces.factories import MembershipFactory, UserFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

IMAGE_ID = UUID("6f1c1f3e-0000-4000-8000-000000000001")


class TestAccountPhoto:
    def test_a_person_without_a_photo(self) -> None:
        member = MembershipFactory.create()

        assert account_photo.execute(member.user_id) == AccountPhoto(enabled=True, image_id=None)

    def test_a_person_with_a_photo(self) -> None:
        member = MembershipFactory.create(image_id=IMAGE_ID)

        assert account_photo.execute(member.user_id) == AccountPhoto(
            enabled=True, image_id=IMAGE_ID
        )

    def test_a_person_with_no_workspace_yet_has_none(self) -> None:
        assert account_photo.execute(UserFactory.create().pk).image_id is None

    def test_without_storage_photos_are_off(self) -> None:
        member = MembershipFactory.create(image_id=IMAGE_ID)
        storages = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=storages):
            assert account_photo.execute(member.user_id) == AccountPhoto(
                enabled=False, image_id=IMAGE_ID
            )
