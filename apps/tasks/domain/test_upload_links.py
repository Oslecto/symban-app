import hashlib
import re
from datetime import UTC, datetime
from uuid import UUID

import pytest

from apps.tasks.domain.upload_links import (
    UploadLink,
    curl_command,
    link_token,
    token_digest,
    upload_path,
)

LINK = UUID("12345678-1234-5678-1234-567812345678")
OTHER = UUID("87654321-4321-8765-4321-876543218765")


@pytest.mark.unit
class TestLinkToken:
    def test_is_the_same_for_the_same_secret_and_id(self) -> None:
        assert link_token("secret", LINK) == link_token("secret", LINK)

    def test_differs_by_id_and_by_secret(self) -> None:
        token = link_token("secret", LINK)

        assert token != link_token("secret", OTHER)
        assert token != link_token("another secret", LINK)

    def test_is_43_url_safe_characters(self) -> None:
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", link_token("secret", LINK))

    def test_does_not_contain_the_id(self) -> None:
        token = link_token("secret", LINK)

        assert LINK.hex not in token
        assert str(LINK) not in token


@pytest.mark.unit
class TestTokenDigest:
    def test_is_the_sha256_of_the_token(self) -> None:
        assert token_digest("abc") == hashlib.sha256(b"abc").hexdigest()


@pytest.mark.unit
class TestUploadLink:
    def test_path_and_curl_carry_the_token(self) -> None:
        link = UploadLink(task_id=7, token="tok", expires_at=datetime(2026, 12, 1, tzinfo=UTC))

        assert link.path == "/upload/tok" == upload_path("tok")
        assert curl_command("https://x.test/upload/tok") == (
            "curl -sS -F file=@<path> https://x.test/upload/tok"
        )
