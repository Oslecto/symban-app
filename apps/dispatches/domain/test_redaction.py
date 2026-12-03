import pytest

from apps.dispatches.domain.redaction import REDACTED, redact

SECRET = "whsec_" + "k" * 43  # pragma: allowlist secret
AUTHORIZATION = "Bearer tok-" + "z" * 30  # pragma: allowlist secret


@pytest.mark.unit
class TestRedact:
    def test_masks_every_secret_wherever_it_appears(self) -> None:
        text = f"No response: {SECRET} and again {SECRET}"

        assert redact(text, [SECRET]) == f"No response: {REDACTED} and again {REDACTED}"

    def test_masks_the_credential_of_an_authorization_value_on_its_own(self) -> None:
        token = AUTHORIZATION.split(" ", 1)[1]

        assert redact(f"echoed {token}", [AUTHORIZATION]) == f"echoed {REDACTED}"
        assert redact(f"sent {AUTHORIZATION}", [AUTHORIZATION]) == f"sent {REDACTED}"

    def test_leaves_text_without_secrets_alone(self) -> None:
        assert redact("HTTP 503", [SECRET, AUTHORIZATION]) == "HTTP 503"

    def test_ignores_empty_and_too_short_values(self) -> None:
        # "" would match everywhere; a value this short is not a credential
        # and masking it would garble the message.
        assert redact("HTTP 401: refused", ["", "401", "Basic x"]) == "HTTP 401: refused"
