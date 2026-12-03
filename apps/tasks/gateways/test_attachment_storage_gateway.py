import io
from collections.abc import Iterator
from pathlib import Path

import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber
from django.conf import settings
from django.core.files.storage import storages
from django.test import override_settings

from apps.tasks.domain.exceptions import AttachmentsNotConfigured
from apps.tasks.gateways import attachment_storage_gateway


def _without_attachments() -> dict[str, object]:
    return {k: v for k, v in settings.STORAGES.items() if k != "attachments"}


# The production backend (config/settings/base.py) with dummy credentials;
# the S3 client is stubbed, so nothing leaves the machine.
S3_ATTACHMENTS = {
    "BACKEND": "storages.backends.s3.S3Storage",
    "OPTIONS": {
        "bucket_name": "attachments",
        "endpoint_url": "https://r2.invalid",
        "access_key": "test-key",
        "secret_key": "test-secret",  # pragma: allowlist secret (a dummy credential)
        "region_name": "auto",
    },
}


@pytest.fixture
def s3_client() -> Iterator[Stubber]:
    """The S3 client of a production-like attachments storage, stubbed:
    every call must be one the test expects (S3 is external, CLAUDE.md)."""
    with override_settings(STORAGES={**settings.STORAGES, "attachments": S3_ATTACHMENTS}):
        client = storages["attachments"].connection.meta.client  # type: ignore[attr-defined] # S3Storage, not the base Storage
        with Stubber(client) as stubber:
            yield stubber
            stubber.assert_no_pending_responses()


@pytest.mark.integration
class TestAttachmentStorageGateway:
    def test_saves_under_the_key_and_reads_it_back(self, attachments_storage: Path) -> None:
        name = attachment_storage_gateway.save("ws/1/abc", b"bytes")

        with attachment_storage_gateway.open_file(name) as file:
            assert (name, file.read()) == ("ws/1/abc", b"bytes")
        assert (attachments_storage / "ws" / "1" / "abc").read_bytes() == b"bytes"

    def test_is_configured_follows_the_storage_alias(self) -> None:
        assert attachment_storage_gateway.is_configured() is True
        with override_settings(STORAGES=_without_attachments()):
            assert attachment_storage_gateway.is_configured() is False

    def test_without_the_alias_saving_says_attachments_are_not_configured(self) -> None:
        with (
            override_settings(STORAGES=_without_attachments()),
            pytest.raises(AttachmentsNotConfigured),
        ):
            attachment_storage_gateway.save("ws/1/abc", b"bytes")


@pytest.mark.integration
class TestReadRange:
    """A piece of a stored file, without reading the rest (K169)."""

    def test_reads_a_piece_from_the_middle_of_a_local_file(self, attachments_storage: Path) -> None:
        attachment_storage_gateway.save("ws/1/abc", b"0123456789")

        assert attachment_storage_gateway.read_range("ws/1/abc", 3, 4) == b"3456"

    def test_reads_the_last_piece_of_a_local_file(self, attachments_storage: Path) -> None:
        attachment_storage_gateway.save("ws/1/abc", b"0123456789")

        assert attachment_storage_gateway.read_range("ws/1/abc", 8, 2) == b"89"

    def test_asks_s3_for_exactly_that_byte_range(self, s3_client: Stubber) -> None:
        # S3File.seek downloads the whole object first; the gateway must ask
        # the bucket for the range itself.
        s3_client.add_response(
            "get_object",
            {"Body": StreamingBody(io.BytesIO(b"3456"), 4)},
            {"Bucket": "attachments", "Key": "ws/1/abc", "Range": "bytes=3-6"},
        )

        assert attachment_storage_gateway.read_range("ws/1/abc", 3, 4) == b"3456"

    def test_without_the_alias_reading_says_attachments_are_not_configured(self) -> None:
        with (
            override_settings(STORAGES=_without_attachments()),
            pytest.raises(AttachmentsNotConfigured),
        ):
            attachment_storage_gateway.read_range("ws/1/abc", 0, 1)
