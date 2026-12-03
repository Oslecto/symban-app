"""The bytes of profile images (K219), next to task attachments in the
"attachments" storage alias (a private R2 bucket in production), under
avatars/<id>.webp."""

from typing import IO
from uuid import UUID

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import InvalidStorageError, Storage, storages
from django.db import transaction

from apps.agents.domain.exceptions import AvatarNotFound, AvatarsNotConfigured
from apps.agents.domain.images import avatar_key

ALIAS = "attachments"


def is_configured() -> bool:
    """Whether this deployment has somewhere to keep images."""
    return ALIAS in settings.STORAGES


def _storage() -> Storage:
    try:
        return storages[ALIAS]
    except InvalidStorageError as exc:
        raise AvatarsNotConfigured() from exc


def save(image_id: UUID, content: bytes) -> None:
    """Store a processed image (domain.process_avatar) under its id. A new
    random id per upload, so nothing is ever overwritten. Raises
    AvatarsNotConfigured; a storage that cannot be reached raises its own
    error (a failure on our side)."""
    _storage().save(avatar_key(image_id), ContentFile(content))


def open_file(image_id: UUID) -> IO[bytes]:
    """The stored bytes, open for reading; the caller closes it. Raises
    AvatarNotFound when they are not there (both the local and the S3
    storages raise FileNotFoundError)."""
    try:
        file: IO[bytes] = _storage().open(avatar_key(image_id), "rb")
    except FileNotFoundError as exc:
        raise AvatarNotFound() from exc
    return file


def delete(image_id: UUID) -> None:
    """Remove the stored bytes; nothing to remove is not an error."""
    _storage().delete(avatar_key(image_id))


def delete_on_commit(image_id: UUID) -> None:
    """Remove a replaced image once the transaction that replaced it
    commits; never on a rollback, when the agent still shows it. Robust: a
    storage that cannot be reached is logged by Django and leaves an
    unreferenced file, never fails a change already committed."""
    transaction.on_commit(lambda: delete(image_id), robust=True)
