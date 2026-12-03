"""What one delivery attempt's response means (#26, CLAUDE.md "Idempotency").

2xx: delivered. 4xx (but 429) and 3xx: the agent's answer is final, so no
retry. 5xx, 429 and no response at all: our side may succeed later, so
retry after a growing delay, until MAX_ATTEMPTS.
"""

from dataclasses import dataclass

# Seconds to wait before attempts 2, 3, 4 and 5.
RETRY_DELAYS = (30, 120, 600, 1800)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1


@dataclass(frozen=True)
class HttpResponse:
    status_code: int


@dataclass(frozen=True)
class NoResponse:
    """Timeout, refused connection, DNS or TLS failure."""

    error: str


@dataclass(frozen=True)
class Delivered:
    status_code: int


@dataclass(frozen=True)
class Retry:
    status_code: int | None
    error: str
    delay_seconds: int


@dataclass(frozen=True)
class Failed:
    status_code: int | None
    error: str


@dataclass(frozen=True)
class NoWebhook:
    """Nothing to send to: the receiver has no webhook (its URL was removed
    after the dispatch was queued). The delivery fails, but that is not the
    receiver misbehaving, so it is never put in error for it."""

    error: str


Outcome = Delivered | Retry | Failed | NoWebhook


def _is_transient(code: int) -> bool:
    return code >= 500 or code == 429


def judge(response: HttpResponse | NoResponse, attempt: int) -> Outcome:
    """The outcome of attempt number `attempt` (1-based)."""
    if isinstance(response, NoResponse):
        return _retry_or_give_up(None, response.error, attempt)
    code = response.status_code
    if 200 <= code < 300:
        return Delivered(status_code=code)
    if _is_transient(code):
        return _retry_or_give_up(code, f"HTTP {code}", attempt)
    if 300 <= code < 400:
        return Failed(status_code=code, error=f"HTTP {code}: redirects are not followed.")
    return Failed(status_code=code, error=f"HTTP {code}: the agent refused the webhook.")


def _retry_or_give_up(code: int | None, error: str, attempt: int) -> Outcome:
    if attempt >= MAX_ATTEMPTS:
        return Failed(status_code=code, error=f"{error} (gave up after {MAX_ATTEMPTS} attempts)")
    return Retry(status_code=code, error=error, delay_seconds=RETRY_DELAYS[attempt - 1])
