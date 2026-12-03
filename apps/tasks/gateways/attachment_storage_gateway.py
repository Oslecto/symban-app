"""The bytes of task attachments (K85), in the "attachments" storage alias
(config/settings/base.py): a private R2 bucket in production, a local folder
in dev, a temporary one in the tests."""

from typing import IO

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import InvalidStorageError, Storage, storages
from storages.backends.s3 import S3Storage

from apps.tasks.domain.exceptions import AttachmentsNotConfigured

ALIAS = "attachments"


def is_configured() -> bool:
    """Whether this deployment has somewhere to keep attachments."""
    return ALIAS in settings.STORAGES


def _storage() -> Storage:
    try:
        return storages[ALIAS]
    except InvalidStorageError as exc:
        raise AttachmentsNotConfigured() from exc


def save(key: str, content: bytes) -> str:
    """Store the bytes under `key` (an id-only path, domain.storage_key) and
    return the name the storage kept. Raises AttachmentsNotConfigured;
    a storage that cannot be reached raises its own error, which callers
    let through as a failure on our side (transient)."""
    return _storage().save(key, ContentFile(content))


def open_file(key: str) -> IO[bytes]:
    """The stored bytes, open for reading; the caller closes it."""
    file: IO[bytes] = _storage().open(key, "rb")
    return file


def read_range(key: str, offset: int, length: int) -> bytes:
    """Bytes [offset, offset + length) of the stored file, without reading
    the rest (K169). `length` is at least 1 (domain.chunk_bounds; S3 has no
    empty range)."""
    storage = _storage()
    if isinstance(storage, S3Storage):
        # S3File.seek downloads the whole object to a temporary file first;
        # a ranged GET reads only the piece. The storage has no `location`
        # (config/settings/base.py), so the key is the object's name.
        answer = storage.connection.meta.client.get_object(
            Bucket=storage.bucket_name, Key=key, Range=f"bytes={offset}-{offset + length - 1}"
        )
        data: bytes = answer["Body"].read()
        return data
    with storage.open(key, "rb") as file:  # a local folder (dev, tests): seek is real
        file.seek(offset)
        piece: bytes = file.read(length)
        return piece
