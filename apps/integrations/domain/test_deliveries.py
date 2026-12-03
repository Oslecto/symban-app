import hashlib

import pytest

from apps.integrations._payload_helpers import real_payload
from apps.integrations.domain.deliveries import (
    MAX_DELIVERY_KEY_LENGTH,
    Extracted,
    delivery_key,
    failure_reason,
    is_json_content_type,
    not_assigned_note,
    parse_delivery_body,
    provided_delivery_id,
)
from apps.integrations.domain.entities import Preview
from apps.integrations.domain.exceptions import DeliveryNotJson
from apps.integrations.domain.rules import Action, Triggered
from apps.integrations.domain.verification import SignatureEncoding, Signing


@pytest.mark.unit
class TestIsJsonContentType:
    @pytest.mark.parametrize(
        "value", ["application/json", "Application/JSON", "application/json; charset=utf-8"]
    )
    def test_accepts_json(self, value: str) -> None:
        assert is_json_content_type(value) is True

    @pytest.mark.parametrize(
        "value", ["", "text/plain", "application/x-www-form-urlencoded", "application/jsonp"]
    )
    def test_refuses_anything_else(self, value: str) -> None:
        assert is_json_content_type(value) is False


@pytest.mark.unit
class TestParseDeliveryBody:
    def test_parses_an_object(self) -> None:
        assert parse_delivery_body(b'{"title": "Disk full"}') == {"title": "Disk full"}

    @pytest.mark.parametrize(
        "body",
        [
            b"",
            b"not json",
            b'"text"',
            b"NaN",
            b"\xff\xfe",
            # The K134.1 guard: deep nesting is refused, not a RecursionError.
            b"[" * 100_000 + b"]" * 100_000,
        ],
    )
    def test_refuses_what_is_not_a_json_object_or_array(self, body: bytes) -> None:
        with pytest.raises(DeliveryNotJson, match="JSON object or array"):
            parse_delivery_body(body)


@pytest.mark.unit
class TestDeliveryKey:
    def test_is_the_providers_id_when_given(self) -> None:
        assert delivery_key(" req-42 ", b"{}") == "req-42"

    def test_is_the_body_hash_without_an_id(self) -> None:
        expected = "sha256:" + hashlib.sha256(b'{"a": 1}').hexdigest()

        assert delivery_key("", b'{"a": 1}') == expected

    def test_hashes_an_id_too_long_to_store(self) -> None:
        long_id = "x" * (MAX_DELIVERY_KEY_LENGTH + 1)

        key = delivery_key(long_id, b"{}")

        assert key == "sha256:" + hashlib.sha256(long_id.encode()).hexdigest()
        assert len(key) <= MAX_DELIVERY_KEY_LENGTH

    def test_keeps_an_id_at_the_limit(self) -> None:
        exact = "y" * MAX_DELIVERY_KEY_LENGTH

        assert delivery_key(exact, b"{}") == exact


@pytest.mark.unit
class TestExtracted:
    def test_round_trips_through_json(self) -> None:
        extracted = Extracted("T", "D", "G", Action.CLOSE, "resolved")

        assert Extracted.from_json(extracted.to_json()) == extracted
        assert extracted.to_json() == {
            "title": "T",
            "description": "D",
            "group": "G",
            "action": "close",
            "event": "resolved",
        }

    def test_an_emails_sender_and_id_round_trip(self) -> None:
        extracted = Extracted("Disk full", "", "", sender="ana@example.com", email_id="e-1")

        assert Extracted.from_json(extracted.to_json()) == extracted
        assert extracted.to_json()["sender"] == "ana@example.com"
        assert extracted.to_json()["email_id"] == "e-1"

    def test_a_row_queued_before_actions_existed_creates(self) -> None:
        found = Extracted.from_json({"title": "T", "description": "D", "group": "G"})

        assert found == Extracted("T", "D", "G", Action.CREATE, "")

    def test_comes_from_a_preview_and_its_action_without_its_missing_paths(self) -> None:
        found = Extracted.of(
            Preview(title="T", description="D", group="", missing=("x",)),
            Triggered(Action.COMMENT, "edited"),
        )

        assert found == Extracted("T", "D", "", Action.COMMENT, "edited")


@pytest.mark.unit
class TestProvidedDeliveryId:
    def test_reads_the_header_the_preset_names(self) -> None:
        signing = Signing("X-Sig", "", SignatureEncoding.HEX, "X-GitHub-Delivery")

        found = provided_delivery_id(signing, {"X-GitHub-Delivery": "abc-1"}, {"id": "x"})

        assert found == "abc-1"

    def test_reads_the_body_path_the_preset_names(self) -> None:
        signing = Signing("X-Sig", "", SignatureEncoding.HEX, delivery_id_path="event_id")

        found = provided_delivery_id(signing, {}, real_payload("typeform_form_response.json"))

        assert found == "LtWXD3crgy"

    def test_a_tally_delivery_is_keyed_by_its_event_id(self) -> None:
        signing = Signing("X-Sig", "", SignatureEncoding.HEX, delivery_id_path="eventId")

        found = provided_delivery_id(signing, {}, real_payload("tally_form_response.json"))

        assert found == "a4cb511e-d513-4fa5-baee-b815d718dfd1"

    @pytest.mark.parametrize("payload", [{}, {"event_id": None}, []])
    def test_is_empty_when_missing(self, payload: object) -> None:
        signing = Signing("X-Sig", "", SignatureEncoding.HEX, delivery_id_path="event_id")

        assert provided_delivery_id(signing, {}, payload) == ""
        assert (
            provided_delivery_id(Signing("X-Sig", "", SignatureEncoding.HEX, "X-Id"), {}, {}) == ""
        )

    def test_a_number_id_is_its_text(self) -> None:
        signing = Signing("X-Sig", "", SignatureEncoding.HEX, delivery_id_path="event_id")

        assert provided_delivery_id(signing, {}, {"event_id": 42}) == "42"


@pytest.mark.unit
def test_a_failure_reason_is_the_errors_message_cut_to_fit() -> None:
    assert failure_reason(ValueError("Task title is required.")) == "Task title is required."
    assert failure_reason(ValueError("x" * 300)) == "x" * 200


@pytest.mark.unit
def test_a_not_assigned_note_says_the_task_stays_and_fits() -> None:
    assert not_assigned_note(ValueError("Agent 3 is archived.")) == (
        "Task created; not assigned: Agent 3 is archived."
    )
    assert len(not_assigned_note(ValueError("x" * 300))) == 200
