import json

import pytest

from apps.integrations.domain.entities import GroupedDone, Mapping, Preset, Verification
from apps.integrations.domain.exceptions import (
    InvalidGroupedDone,
    InvalidIntegrationName,
    InvalidIntegrationSecret,
    InvalidSamplePayload,
    InvalidTemplate,
    InvalidVerification,
    UnknownPreset,
)
from apps.integrations.domain.validators import (
    MAX_SAMPLE_PAYLOAD_BYTES,
    normalize_integration_name,
    normalize_pasted_secret,
    parse_grouped_done,
    parse_preset,
    parse_sample_payload,
    parse_verification,
    validate_mapping,
)


@pytest.mark.unit
class TestNormalizeIntegrationName:
    def test_strips_and_collapses_whitespace(self) -> None:
        assert normalize_integration_name("  Sentry   prod ") == "Sentry prod"

    def test_keeps_forty_characters(self) -> None:
        assert normalize_integration_name("x" * 40) == "x" * 40

    @pytest.mark.parametrize(
        ("name", "message"),
        [
            ("   ", "Integration name is required."),
            ("x" * 41, "Integration name must be at most 40 characters."),
        ],
    )
    def test_refuses_blank_and_long_names(self, name: str, message: str) -> None:
        with pytest.raises(InvalidIntegrationName, match=message):
            normalize_integration_name(name)


@pytest.mark.unit
class TestParseChoices:
    def test_parses_a_known_preset(self) -> None:
        assert parse_preset("generic_json") is Preset.GENERIC_JSON

    def test_refuses_an_unknown_preset(self) -> None:
        with pytest.raises(
            UnknownPreset,
            match=r"^Pick one of the presets: generic_json, sentry, github_issues, typeform, tally, form, email\.$",
        ):
            parse_preset("jira")

    @pytest.mark.parametrize(
        ("value", "expected"), [("reopen", GroupedDone.REOPEN), ("new", GroupedDone.NEW)]
    )
    def test_parses_grouped_done(self, value: str, expected: GroupedDone) -> None:
        assert parse_grouped_done(value) is expected

    def test_refuses_an_unknown_grouped_done(self) -> None:
        with pytest.raises(InvalidGroupedDone, match=r"^on_grouped_done must be reopen or new\.$"):
            parse_grouped_done("ignore")


@pytest.mark.unit
class TestValidateMapping:
    def test_a_valid_mapping_comes_back_unchanged(self) -> None:
        mapping = Mapping("{title}", "", "{id}")

        assert validate_mapping(mapping) == mapping

    @pytest.mark.parametrize(
        ("mapping", "message"),
        [
            (Mapping("  ", "", ""), "Title template is required."),
            (Mapping("x" * 501, "", ""), "Title template must be at most 500 characters."),
            (Mapping("t", "x" * 5001, ""), "Description template must be at most 5000 characters."),
            (Mapping("t", "", "x" * 501), "Group by template must be at most 500 characters."),
            (Mapping("{t", "", ""), "Title template: Close every"),
            (Mapping("t", "x}", ""), "Description template: Open every"),
            (Mapping("t", "", "{}"), "Group by template: Write a path"),
        ],
    )
    def test_refuses_an_invalid_template(self, mapping: Mapping, message: str) -> None:
        with pytest.raises(InvalidTemplate, match=message):
            validate_mapping(mapping)


@pytest.mark.unit
class TestParseSamplePayload:
    def test_parses_a_json_object(self) -> None:
        assert parse_sample_payload('{"title": "Hi", "n": [1]}') == {"title": "Hi", "n": [1]}

    def test_parses_a_json_array(self) -> None:
        assert parse_sample_payload("[1, 2]") == [1, 2]

    @pytest.mark.parametrize("text", ["", "{", "not json", "NaN"])
    def test_refuses_text_that_is_not_json(self, text: str) -> None:
        with pytest.raises(InvalidSamplePayload, match=r"^The sample payload is not valid JSON\.$"):
            parse_sample_payload(text)

    def test_refuses_json_nested_too_deep_to_parse(self) -> None:
        # K134.1 review: the parser recurses; this used to escape as a
        # RecursionError (a 500 on /mcp) instead of an invalid payload.
        with pytest.raises(InvalidSamplePayload, match=r"^The sample payload is not valid JSON\.$"):
            parse_sample_payload("[" * 100_000 + "]" * 100_000)

    def test_refuses_a_json_scalar(self) -> None:
        with pytest.raises(InvalidSamplePayload, match="must be a JSON object or array"):
            parse_sample_payload('"text"')

    def test_refuses_a_payload_over_the_delivery_limit(self) -> None:
        text = json.dumps({"a": "x" * MAX_SAMPLE_PAYLOAD_BYTES})

        with pytest.raises(InvalidSamplePayload, match="at most 256 KB"):
            parse_sample_payload(text)

    def test_the_limit_counts_bytes_not_characters(self) -> None:
        text = json.dumps({"a": "ç" * (MAX_SAMPLE_PAYLOAD_BYTES // 2)}, ensure_ascii=False)

        with pytest.raises(InvalidSamplePayload, match="at most 256 KB"):
            parse_sample_payload(text)


@pytest.mark.unit
class TestNormalizePastedSecret:
    def test_strips_the_surrounding_whitespace(self) -> None:
        assert normalize_pasted_secret("  abc123  ") == "abc123"

    def test_keeps_two_hundred_characters(self) -> None:
        assert normalize_pasted_secret("s" * 200) == "s" * 200

    @pytest.mark.parametrize(
        ("secret", "message"),
        [
            ("   ", "Paste the provider's secret."),
            ("s" * 201, "The secret must be at most 200 characters."),
            ("two words", "The secret cannot contain spaces or line breaks."),
            ("a\nb", "The secret cannot contain spaces or line breaks."),
        ],
    )
    def test_refuses_blank_long_or_spaced_secrets(self, secret: str, message: str) -> None:
        with pytest.raises(InvalidIntegrationSecret, match=message):
            normalize_pasted_secret(secret)


@pytest.mark.unit
class TestParseVerification:
    @pytest.mark.parametrize("value", ["hmac", "token"])
    def test_accepts_the_two_kinds(self, value: str) -> None:
        assert parse_verification(value) is Verification(value)

    def test_refuses_anything_else(self) -> None:
        with pytest.raises(InvalidVerification, match="hmac or token"):
            parse_verification("basic")
