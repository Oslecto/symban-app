"""Secrets never reach a stored error or a health message (CLAUDE.md,
"Obvious security"): a receiver can echo its own credential back in an
error, and an error can quote what it failed on."""

from collections.abc import Iterable

REDACTED = "[redacted]"
# Shorter values are not credentials (an auth scheme, a status code), and
# masking them would garble the message without protecting anything.
_MIN_SECRET_LENGTH = 8


def _candidates(secret: str) -> list[str]:
    # An Authorization value is "<scheme> <credential>": the credential can
    # show up on its own, without the scheme.
    parts = [secret, secret.split(" ", 1)[-1]]
    return [part for part in parts if len(part) >= _MIN_SECRET_LENGTH]


def redact(text: str, secrets: Iterable[str]) -> str:
    """`text` with every occurrence of each secret replaced by REDACTED."""
    for secret in secrets:
        for candidate in _candidates(secret):
            text = text.replace(candidate, REDACTED)
    return text
