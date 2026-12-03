from datetime import UTC, datetime, timedelta

import pytest

from apps.integrations.domain.entities import IntegrationStatus
from apps.integrations.domain.form_sending import (
    FORM_LIMIT,
    SENDER_LIMIT,
    FormState,
    RateLimit,
    answers_from_post,
    client_ip,
    extra_name,
    form_state,
    same_origin,
    sender_key,
    submission_key,
)
from apps.integrations.domain.public_form import DEFAULT_FORM, read_answers

AT = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)


@pytest.mark.unit
class TestLimits:
    def test_the_limits_are_adr_003s(self) -> None:
        assert (SENDER_LIMIT.limit, SENDER_LIMIT.window) == (5, timedelta(minutes=10))
        assert (FORM_LIMIT.limit, FORM_LIMIT.window) == (100, timedelta(hours=1))

    def test_a_bucket_names_the_fixed_window_it_falls_in(self) -> None:
        limit = RateLimit(5, timedelta(minutes=10))

        assert limit.bucket("k", AT) == limit.bucket("k", AT + timedelta(minutes=9, seconds=59))
        assert limit.bucket("k", AT) != limit.bucket("k", AT + timedelta(minutes=10))
        assert limit.bucket("k", AT) == f"k:{int(AT.timestamp()) // 600}"

    def test_a_bucket_is_per_name(self) -> None:
        assert SENDER_LIMIT.bucket("a", AT) != SENDER_LIMIT.bucket("b", AT)


@pytest.mark.unit
class TestSenderKey:
    def test_the_ip_never_shows_in_the_key(self) -> None:
        key = sender_key("secret", "203.0.113.7", "ig_form")

        assert "203.0.113.7" not in key
        assert key.startswith("sender:") and len(key) == len("sender:") + 64

    def test_one_connection_has_one_key_per_form(self) -> None:
        same = sender_key("secret", "203.0.113.7", "ig_form")

        assert sender_key("secret", "203.0.113.7", "ig_form") == same
        assert sender_key("secret", "203.0.113.7", "ig_other") != same
        assert sender_key("secret", "203.0.113.8", "ig_form") != same
        assert sender_key("other secret", "203.0.113.7", "ig_form") != same

    def test_one_ipv6_machine_is_one_sender(self) -> None:
        # An IPv6 sender owns a whole /64: every address in it is one
        # connection, or one machine could rotate past its limit (review #228).
        same = sender_key("secret", "2001:db8:1:2::1", "ig_form")

        assert sender_key("secret", "2001:db8:1:2:ffff:abcd:1234:5678", "ig_form") == same
        assert sender_key("secret", "2001:DB8:1:2::9", "ig_form") == same
        assert sender_key("secret", "2001:db8:1:3::1", "ig_form") != same

    def test_ipv4_keeps_its_whole_address(self) -> None:
        assert sender_key("secret", "203.0.113.7", "ig_form") != sender_key(
            "secret", "203.0.113.8", "ig_form"
        )

    def test_a_value_that_is_not_an_ip_is_keyed_as_given(self) -> None:
        assert sender_key("secret", "unknown", "ig_form") != sender_key(
            "secret", "other", "ig_form"
        )


@pytest.mark.unit
class TestSubmissionKey:
    def test_is_the_nonces_hash(self) -> None:
        key = submission_key("abc")

        assert key == "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        assert submission_key("abd") != key


@pytest.mark.unit
class TestClientIp:
    def test_the_proxys_header_wins_over_the_socket(self) -> None:
        assert client_ip(" 203.0.113.7 ", "10.0.0.2") == "203.0.113.7"

    def test_a_list_takes_the_hop_the_proxy_added_last(self) -> None:
        assert client_ip("198.51.100.1, 203.0.113.7", "10.0.0.2") == "203.0.113.7"

    def test_without_the_header_the_socket_is_the_client(self) -> None:
        assert client_ip("", "127.0.0.1") == "127.0.0.1"
        assert client_ip(" , ", "127.0.0.1") == "127.0.0.1"


@pytest.mark.unit
class TestSameOrigin:
    @pytest.mark.parametrize("origin", [None, "", "https://symban.app", "HTTPS://Symban.app/"])
    def test_takes_its_own_origin_or_none(self, origin: str | None) -> None:
        assert same_origin(origin, "https://symban.app") is True

    @pytest.mark.parametrize(
        "origin", ["https://evil.example", "null", "http://symban.app", "https://symban.app:444"]
    )
    def test_refuses_any_other(self, origin: str) -> None:
        assert same_origin(origin, "https://symban.app") is False


@pytest.mark.unit
class TestFormState:
    @pytest.mark.parametrize(
        ("status", "state"),
        [
            (IntegrationStatus.ON, FormState.OPEN),
            (IntegrationStatus.OFF, FormState.CLOSED),
            (IntegrationStatus.NEEDS_SPAM_CHECK, FormState.NOT_READY),
        ],
    )
    def test_follows_the_integrations_status(
        self, status: IntegrationStatus, state: FormState
    ) -> None:
        assert form_state(status) is state


@pytest.mark.unit
class TestAnswersFromPost:
    def test_names_the_extras_by_their_position(self) -> None:
        assert extra_name(0) == "extra-0"

    def test_reads_what_read_answers_takes(self) -> None:
        values = {
            "subject": "Access",
            "details": "Please",
            "email": "ana@example.com",
            "extra-0": "A question",
            "csrfmiddlewaretoken": "ignored",
        }

        answers = answers_from_post(DEFAULT_FORM, values)

        assert answers == {
            "subject": "Access",
            "details": "Please",
            "email": "ana@example.com",
            "fields": {"What is it about?": "A question"},
        }
        assert read_answers(DEFAULT_FORM, answers).extras == (("What is it about?", "A question"),)

    def test_a_field_left_out_is_empty(self) -> None:
        assert answers_from_post(DEFAULT_FORM, {}) == {
            "subject": "",
            "details": "",
            "email": "",
            "fields": {"What is it about?": ""},
        }
