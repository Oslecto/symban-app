import re
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from apps.dispatches.domain.signing import signature_header

DOC = Path(__file__).resolve().parents[3] / "docs" / "webhooks.md"
SECRET = "whsec_doc"  # pragma: allowlist secret  (a made-up test secret)


def _documented_check() -> Callable[[str, dict[str, str], bytes], bool]:
    """The `is_from_kanban` function exactly as docs/webhooks.md shows it."""
    (code,) = re.findall(r"```python\n(.*?)```", DOC.read_text(), flags=re.DOTALL)
    namespace: dict[str, object] = {}
    exec(code, namespace)  # Our own doc, run so the snippet cannot drift.
    check = namespace["is_from_kanban"]
    assert callable(check)
    return check


@pytest.mark.unit
class TestDocumentedSnippet:
    def test_accepts_what_kanban_signs(self) -> None:
        body = b'{"event":"test"}'
        now = int(time.time())
        headers = {
            "X-Symban-Timestamp": str(now),
            "X-Symban-Signature": signature_header(SECRET, now, body),
        }

        assert _documented_check()(SECRET, headers, body) is True

    def test_rejects_a_tampered_body_or_an_old_timestamp(self) -> None:
        body = b'{"event":"test"}'
        old = int(time.time()) - 301
        fresh = int(time.time())
        check = _documented_check()

        tampered = {
            "X-Symban-Timestamp": str(fresh),
            "X-Symban-Signature": signature_header(SECRET, fresh, body),
        }
        stale = {
            "X-Symban-Timestamp": str(old),
            "X-Symban-Signature": signature_header(SECRET, old, body),
        }
        assert check(SECRET, tampered, b'{"event":"evil"}') is False
        assert check(SECRET, stale, body) is False

    def test_rejects_a_unicode_digit_timestamp(self) -> None:
        # K192: "²".isdigit() is True and int("²") raised in the agent's code.
        headers = {"X-Symban-Timestamp": "²", "X-Symban-Signature": "sha256=00"}

        assert _documented_check()(SECRET, headers, b"{}") is False
