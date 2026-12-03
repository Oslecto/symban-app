import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from apps.lifecycle.domain.onboarding import (
    GIVE_UP_AFTER,
    MAX_ATTEMPTS,
    OnboardingKind,
    OnboardingPayload,
    SendOutcome,
    error_name,
    gives_up,
    is_events_url,
    is_external_signup,
    outcome,
    request_id,
    signature,
)

AT = datetime(2026, 11, 22, 13, 0, tzinfo=timezone(timedelta(hours=-3)))
PAYLOAD = OnboardingPayload(
    kind=OnboardingKind.AGENT_CONNECTED,
    user_id=42,
    workspace_id=7,
    workspace_name="Acme",
    email="ana@example.com",
    method="invite",
    at=AT,
)


@pytest.mark.unit
class TestPayload:
    def test_the_body_carries_the_event_and_the_persons_block_in_utc(self) -> None:
        assert json.loads(PAYLOAD.body()) == {
            "event": "agent_connected",
            "user_id": 42,
            "workspace": {"id": 7, "name": "Acme"},
            "email": "ana@example.com",
            "method": "invite",
            "at": "2026-11-22T16:00:00+00:00",
        }

    def test_the_request_id_is_one_per_event_and_person(self) -> None:
        assert PAYLOAD.request_id() == "onb-agent_connected-42"
        assert request_id(OnboardingKind.SIGNUP, 42) == "onb-signup-42"


@pytest.mark.unit
class TestSignature:
    def test_is_the_hmac_sha256_of_the_body(self) -> None:
        body = b'{"event": "signup"}'
        expected = hmac.new(b"symh_secret", body, hashlib.sha256).hexdigest()

        assert signature("symh_secret", body) == f"sha256={expected}"


@pytest.mark.unit
class TestIsExternalSignup:
    def test_someone_outside_the_team_in_their_own_workspace_is_external(self) -> None:
        assert is_external_signup(5, 5, frozenset({2, 3}))

    def test_a_team_member_is_not(self) -> None:
        assert not is_external_signup(2, 2, frozenset({2, 3}))

    def test_joining_a_team_members_workspace_is_not(self) -> None:
        assert not is_external_signup(5, 3, frozenset({2, 3}))

    def test_without_an_owner_only_the_person_counts(self) -> None:
        assert is_external_signup(5, None, frozenset({2}))


@pytest.mark.unit
class TestOutcome:
    @pytest.mark.parametrize("status", [200, 202])
    def test_accepted_or_duplicate_is_sent(self, status: int) -> None:
        assert outcome(status) is SendOutcome.SENT

    @pytest.mark.parametrize("status", [None, 429, 500, 502, 503])
    def test_no_answer_too_many_or_a_server_error_is_retried(self, status: int | None) -> None:
        assert outcome(status) is SendOutcome.RETRY

    @pytest.mark.parametrize("status", [400, 401, 404, 410, 413, 415])
    def test_a_configuration_error_fails(self, status: int) -> None:
        assert outcome(status) is SendOutcome.FAILED


@pytest.mark.unit
class TestErrorName:
    def test_names_the_status(self) -> None:
        assert error_name(503) == "http_503"

    def test_names_a_timeout(self) -> None:
        assert error_name(None, timed_out=True) == "timeout"

    def test_names_the_network(self) -> None:
        assert error_name(None) == "network"


@pytest.mark.unit
class TestGivesUp:
    NOW = datetime(2026, 11, 22, 16, 0, tzinfo=UTC)

    def test_keeps_trying_a_young_row_with_attempts_left(self) -> None:
        assert not gives_up(MAX_ATTEMPTS - 1, self.NOW - timedelta(hours=1), self.NOW)

    def test_gives_up_after_the_last_attempt(self) -> None:
        assert gives_up(MAX_ATTEMPTS, self.NOW, self.NOW)

    def test_gives_up_after_a_day(self) -> None:
        assert gives_up(1, self.NOW - GIVE_UP_AFTER, self.NOW)


@pytest.mark.unit
class TestEventsUrl:
    @pytest.mark.parametrize(
        "url",
        [
            "https://symban.app/hooks/ig_x/",
            "http://localhost:8000/hooks/ig_x/",
            "http://127.0.0.1:8000/hooks/ig_x/",
        ],
    )
    def test_https_or_local_http(self, url: str) -> None:
        assert is_events_url(url)

    @pytest.mark.parametrize(
        "url", ["http://symban.app/hooks/ig_x/", "ftp://symban.app/", "https://", "symban.app"]
    )
    def test_refuses_the_rest(self, url: str) -> None:
        assert not is_events_url(url)
