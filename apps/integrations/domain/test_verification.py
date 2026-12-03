import base64
import hashlib
import hmac

import pytest

from apps.integrations.domain.entities import Preset
from apps.integrations.domain.verification import (
    PRESET_SIGNING,
    SECRET_SCHEME,
    SignatureEncoding,
    Signing,
    bearer_matches,
    hash_secret,
    issue_secret,
    signature_matches,
)

SECRET = SECRET_SCHEME + "k" * 43  # pragma: allowlist secret
BODY = b'{"title": "Disk full"}'
HEX = Signing("X-Sig", "sha256=", SignatureEncoding.HEX, "X-Id")
B64 = Signing("X-Sig", "", SignatureEncoding.BASE64, "X-Id")


def _digest() -> bytes:
    return hmac.new(SECRET.encode(), BODY, hashlib.sha256).digest()


@pytest.mark.unit
class TestSignatureMatches:
    def test_accepts_the_prefixed_hex_hmac_of_the_body(self) -> None:
        assert signature_matches(SECRET, BODY, "sha256=" + _digest().hex(), HEX) is True

    def test_accepts_uppercase_hex(self) -> None:
        assert signature_matches(SECRET, BODY, "sha256=" + _digest().hex().upper(), HEX) is True

    def test_accepts_a_base64_hmac(self) -> None:
        given = base64.b64encode(_digest()).decode()

        assert signature_matches(SECRET, BODY, given, B64) is True

    @pytest.mark.parametrize(
        "given",
        [
            "",
            "sha256=",
            _digest().hex(),  # the prefix is part of the signature
            "sha256=" + hmac.new(b"other", BODY, hashlib.sha256).hexdigest(),
            "sha256=" + "é" * 64,
        ],
    )
    def test_refuses_anything_else(self, given: str) -> None:
        assert signature_matches(SECRET, BODY, given, HEX) is False

    def test_refuses_the_signature_of_another_body(self) -> None:
        assert signature_matches(SECRET, b"{}", "sha256=" + _digest().hex(), HEX) is False


@pytest.mark.unit
class TestBearerMatches:
    def test_accepts_the_token_whose_hash_is_stored(self) -> None:
        assert bearer_matches(hash_secret(SECRET), f"Bearer {SECRET}") is True

    def test_the_scheme_ignores_case(self) -> None:
        assert bearer_matches(hash_secret(SECRET), f"bearer {SECRET}") is True

    @pytest.mark.parametrize(
        "authorization", ["", "Bearer", "Bearer ", f"Basic {SECRET}", f"Bearer {SECRET}x"]
    )
    def test_refuses_anything_else(self, authorization: str) -> None:
        assert bearer_matches(hash_secret(SECRET), authorization) is False


@pytest.mark.unit
class TestSecrets:
    def test_a_secret_carries_the_scheme_the_scrubber_knows(self) -> None:
        assert issue_secret("abc") == "symh_abc"

    def test_the_hash_is_the_sha256_hex(self) -> None:
        assert hash_secret("symh_abc") == hashlib.sha256(b"symh_abc").hexdigest()


# GitHub's official test vector (docs.github.com, "Validating webhook
# deliveries"); the base64 form computed independently with
# `openssl dgst -sha256 -hmac "$KEY" -binary | base64`.
VECTOR_KEY = "It's a Secret to Everybody"  # pragma: allowlist secret
VECTOR_BODY = b"Hello, World!"
VECTOR_HEX = (
    "757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17"  # pragma: allowlist secret
)
VECTOR_BASE64 = "dXEH6g6yUJ/CESIczphLijdXC211hsIsRvQ3nIsEPhc="  # pragma: allowlist secret


@pytest.mark.unit
def test_every_preset_says_how_it_is_signed() -> None:
    # A public form (K135) is sent from Symban's own page: nothing signs it.
    # An email (K136) comes through Resend's one webhook, checked for all.
    # Sign-ups (K321) are recorded by this instance itself: nothing sends them.
    assert set(PRESET_SIGNING) == set(Preset) - {Preset.FORM, Preset.EMAIL, Preset.SIGNUPS}
    assert PRESET_SIGNING[Preset.GENERIC_JSON] == Signing(
        "X-Symban-Signature", "sha256=", SignatureEncoding.HEX, "X-Request-Id"
    )
    assert PRESET_SIGNING[Preset.SENTRY] == Signing(
        "Sentry-Hook-Signature", "", SignatureEncoding.HEX, "Request-ID"
    )
    assert PRESET_SIGNING[Preset.GITHUB_ISSUES] == Signing(
        "X-Hub-Signature-256", "sha256=", SignatureEncoding.HEX, "X-GitHub-Delivery"
    )
    assert PRESET_SIGNING[Preset.TYPEFORM] == Signing(
        "Typeform-Signature", "sha256=", SignatureEncoding.BASE64, delivery_id_path="event_id"
    )
    assert PRESET_SIGNING[Preset.TALLY] == Signing(
        "Tally-Signature", "", SignatureEncoding.BASE64, delivery_id_path="eventId"
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("preset", "given"),
    [
        (Preset.SENTRY, VECTOR_HEX),
        (Preset.GITHUB_ISSUES, "sha256=" + VECTOR_HEX),
        (Preset.TYPEFORM, "sha256=" + VECTOR_BASE64),
        (Preset.TALLY, VECTOR_BASE64),
    ],
)
def test_each_preset_accepts_the_known_vector_as_its_provider_sends_it(
    preset: Preset, given: str
) -> None:
    signing = PRESET_SIGNING[preset]

    assert signature_matches(VECTOR_KEY, VECTOR_BODY, given, signing) is True
    assert signature_matches(VECTOR_KEY, VECTOR_BODY + b" ", given, signing) is False
    assert signature_matches(VECTOR_KEY + "x", VECTOR_BODY, given, signing) is False


@pytest.mark.unit
@pytest.mark.parametrize(
    ("preset", "given"),
    [
        (Preset.SENTRY, "sha256=" + VECTOR_HEX),  # Sentry sends no prefix
        (Preset.GITHUB_ISSUES, VECTOR_HEX),  # GitHub always prefixes
        (Preset.TYPEFORM, VECTOR_BASE64),
        (Preset.TALLY, "sha256=" + VECTOR_BASE64),
        (Preset.TYPEFORM, "sha256=" + VECTOR_HEX),  # hex where base64 is due
    ],
)
def test_each_preset_refuses_another_providers_format(preset: Preset, given: str) -> None:
    assert signature_matches(VECTOR_KEY, VECTOR_BODY, given, PRESET_SIGNING[preset]) is False
