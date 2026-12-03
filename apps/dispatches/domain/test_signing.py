import hashlib
import hmac

import pytest

from apps.dispatches.domain.signing import signature_header, verify_signature

SECRET = "whsec_test"  # pragma: allowlist secret  (a made-up test secret)
BODY = b'{"event":"test"}'


@pytest.mark.unit
class TestSignatureHeader:
    def test_is_hmac_sha256_of_timestamp_dot_body(self) -> None:
        expected = hmac.new(SECRET.encode(), b"1700000000." + BODY, hashlib.sha256).hexdigest()

        assert signature_header(SECRET, 1700000000, BODY) == f"sha256={expected}"

    def test_changes_with_the_timestamp(self) -> None:
        assert signature_header(SECRET, 1, BODY) != signature_header(SECRET, 2, BODY)


@pytest.mark.unit
class TestVerifySignature:
    def test_accepts_a_fresh_signature(self) -> None:
        header = signature_header(SECRET, 1000, BODY)

        assert verify_signature(SECRET, header, "1000", BODY, now=1100) is True

    @pytest.mark.parametrize(
        ("secret", "body", "now"),
        [("whsec_other", BODY, 1100), (SECRET, b"{}", 1100), (SECRET, BODY, 1000 + 301)],
    )
    def test_rejects_a_wrong_secret_a_changed_body_or_a_stale_timestamp(
        self, secret: str, body: bytes, now: int
    ) -> None:
        header = signature_header(SECRET, 1000, BODY)

        assert verify_signature(secret, header, "1000", body, now=now) is False

    @pytest.mark.parametrize("timestamp", ["²", "\u0661\u0660\u0660\u0660"])
    def test_rejects_a_timestamp_in_unicode_digits(self, timestamp: str) -> None:
        # K192: "²".isdigit() is True and int("²") raised; Arabic-Indic "1000" is int 1000.
        header = signature_header(SECRET, 1000, BODY)

        assert verify_signature(SECRET, header, timestamp, BODY, now=1000) is False

    def test_rejects_a_timestamp_that_is_not_a_number(self) -> None:
        assert verify_signature(SECRET, "sha256=00", "soon", BODY, now=1000) is False
