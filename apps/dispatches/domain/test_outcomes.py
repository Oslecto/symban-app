import pytest

from apps.dispatches.domain.outcomes import (
    MAX_ATTEMPTS,
    RETRY_DELAYS,
    Delivered,
    Failed,
    HttpResponse,
    NoResponse,
    Retry,
    judge,
)


@pytest.mark.unit
class TestJudge:
    @pytest.mark.parametrize("code", [200, 201, 204, 299])
    def test_2xx_is_delivered(self, code: int) -> None:
        assert judge(HttpResponse(code), attempt=1) == Delivered(status_code=code)

    @pytest.mark.parametrize("code", [400, 401, 404, 410, 422])
    def test_4xx_fails_without_retry(self, code: int) -> None:
        assert judge(HttpResponse(code), attempt=1) == Failed(
            status_code=code, error=f"HTTP {code}: the agent refused the webhook."
        )

    @pytest.mark.parametrize("code", [301, 302, 307])
    def test_a_redirect_fails_without_retry(self, code: int) -> None:
        assert judge(HttpResponse(code), attempt=1) == Failed(
            status_code=code, error=f"HTTP {code}: redirects are not followed."
        )

    @pytest.mark.parametrize("code", [429, 500, 502, 503])
    def test_5xx_and_429_retry_with_growing_delays(self, code: int) -> None:
        assert judge(HttpResponse(code), attempt=1) == Retry(
            status_code=code, error=f"HTTP {code}", delay_seconds=RETRY_DELAYS[0]
        )
        assert judge(HttpResponse(code), attempt=2) == Retry(
            status_code=code, error=f"HTTP {code}", delay_seconds=RETRY_DELAYS[1]
        )

    def test_no_response_retries(self) -> None:
        assert judge(NoResponse("Timed out"), attempt=1) == Retry(
            status_code=None, error="Timed out", delay_seconds=RETRY_DELAYS[0]
        )

    def test_the_last_attempt_fails_instead_of_retrying(self) -> None:
        assert judge(NoResponse("Timed out"), attempt=MAX_ATTEMPTS) == Failed(
            status_code=None, error=f"Timed out (gave up after {MAX_ATTEMPTS} attempts)"
        )
        assert judge(HttpResponse(503), attempt=MAX_ATTEMPTS) == Failed(
            status_code=503, error=f"HTTP 503 (gave up after {MAX_ATTEMPTS} attempts)"
        )

    def test_delays_grow_and_allow_one_retry_per_entry(self) -> None:
        assert list(RETRY_DELAYS) == sorted(RETRY_DELAYS)
        assert len(RETRY_DELAYS) + 1 == MAX_ATTEMPTS
