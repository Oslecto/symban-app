from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from django.conf import settings
from django.db import transaction
from django.test import override_settings

from apps.agents.domain.exceptions import AvatarNotFound, AvatarsNotConfigured
from apps.agents.gateways import avatar_storage_gateway


def _without_attachments() -> dict[str, object]:
    return {k: v for k, v in settings.STORAGES.items() if k != "attachments"}


@pytest.mark.integration
class TestAvatarStorageGateway:
    def test_saves_under_avatars_and_reads_it_back(self, attachments_storage: Path) -> None:
        image_id = uuid4()

        avatar_storage_gateway.save(image_id, b"webp bytes")

        with avatar_storage_gateway.open_file(image_id) as file:
            assert file.read() == b"webp bytes"
        assert (attachments_storage / "avatars" / f"{image_id}.webp").read_bytes() == b"webp bytes"

    def test_deletes_the_stored_bytes(self, attachments_storage: Path) -> None:
        image_id = uuid4()
        avatar_storage_gateway.save(image_id, b"webp bytes")

        avatar_storage_gateway.delete(image_id)

        assert not (attachments_storage / "avatars" / f"{image_id}.webp").exists()

    def test_deleting_what_is_not_there_does_nothing(self, attachments_storage: Path) -> None:
        avatar_storage_gateway.delete(uuid4())

        assert not (attachments_storage / "avatars").exists()

    def test_a_missing_file_is_not_found(self, attachments_storage: Path) -> None:
        # An id whose bytes are gone is the same 404 as an unknown id, never
        # a 500 (K219.1 review).
        with pytest.raises(AvatarNotFound):
            avatar_storage_gateway.open_file(uuid4())

    @pytest.mark.django_db
    def test_delete_on_commit_waits_for_the_commit(
        self, attachments_storage: Path, django_capture_on_commit_callbacks: Any
    ) -> None:
        image_id = uuid4()
        avatar_storage_gateway.save(image_id, b"webp bytes")
        path = attachments_storage / "avatars" / f"{image_id}.webp"

        with django_capture_on_commit_callbacks(execute=True), transaction.atomic():
            avatar_storage_gateway.delete_on_commit(image_id)
            assert path.exists()

        assert not path.exists()

    @pytest.mark.django_db
    def test_delete_on_commit_keeps_the_file_on_rollback(
        self, attachments_storage: Path, django_capture_on_commit_callbacks: Any
    ) -> None:
        image_id = uuid4()
        avatar_storage_gateway.save(image_id, b"webp bytes")

        with (
            django_capture_on_commit_callbacks(execute=True) as callbacks,
            pytest.raises(RuntimeError),
            transaction.atomic(),
        ):
            avatar_storage_gateway.delete_on_commit(image_id)
            raise RuntimeError("rolled back")

        assert callbacks == []

        assert (attachments_storage / "avatars" / f"{image_id}.webp").exists()

    def test_is_configured_follows_the_attachments_storage(self) -> None:
        assert avatar_storage_gateway.is_configured() is True
        with override_settings(STORAGES=_without_attachments()):
            assert avatar_storage_gateway.is_configured() is False

    @pytest.mark.parametrize("operation", ["save", "open_file", "delete"])
    def test_without_the_storage_every_operation_says_not_configured(self, operation: str) -> None:
        image_id = uuid4()
        call = {
            "save": lambda: avatar_storage_gateway.save(image_id, b"x"),
            "open_file": lambda: avatar_storage_gateway.open_file(image_id),
            "delete": lambda: avatar_storage_gateway.delete(image_id),
        }[operation]

        with (
            override_settings(STORAGES=_without_attachments()),
            pytest.raises(AvatarsNotConfigured),
        ):
            call()
