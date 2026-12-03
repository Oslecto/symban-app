import hashlib
import tracemalloc

import pytest

from apps.integrations.domain.entities import (
    PRESET_MAPPINGS,
    IntegrationStatus,
    Mapping,
    Preset,
    Preview,
    integration_status,
    preview,
)


@pytest.mark.unit
class TestIntegrationStatus:
    @pytest.mark.parametrize(
        ("enabled", "has_secret", "expected"),
        [
            (True, True, IntegrationStatus.ON),
            (True, False, IntegrationStatus.NEEDS_SECRET),
            (False, True, IntegrationStatus.OFF),
            (False, False, IntegrationStatus.OFF),
        ],
    )
    def test_status_follows_the_switch_then_the_secret(
        self, enabled: bool, has_secret: bool, expected: IntegrationStatus
    ) -> None:
        status = integration_status(
            enabled=enabled,
            preset=Preset.GENERIC_JSON,
            has_secret=has_secret,
            spam_check_ready=False,
        )

        assert status is expected

    @pytest.mark.parametrize(
        ("enabled", "expected"), [(True, IntegrationStatus.ON), (False, IntegrationStatus.OFF)]
    )
    def test_a_public_form_needs_no_secret(
        self, enabled: bool, expected: IntegrationStatus
    ) -> None:
        status = integration_status(
            enabled=enabled, preset=Preset.FORM, has_secret=False, spam_check_ready=True
        )

        assert status is expected

    @pytest.mark.parametrize(
        ("enabled", "expected"),
        [(True, IntegrationStatus.NEEDS_SPAM_CHECK), (False, IntegrationStatus.OFF)],
    )
    def test_a_public_form_without_its_spam_check_takes_nothing(
        self, enabled: bool, expected: IntegrationStatus
    ) -> None:
        status = integration_status(
            enabled=enabled, preset=Preset.FORM, has_secret=False, spam_check_ready=False
        )

        assert status is expected

    @pytest.mark.parametrize(
        ("enabled", "has_address", "expected"),
        [
            (True, True, IntegrationStatus.ON),
            (True, False, IntegrationStatus.NEEDS_ADDRESS),
            (False, True, IntegrationStatus.OFF),
            (False, False, IntegrationStatus.OFF),
        ],
    )
    def test_an_email_integration_needs_its_address(
        self, enabled: bool, has_address: bool, expected: IntegrationStatus
    ) -> None:
        status = integration_status(
            enabled=enabled, preset=Preset.EMAIL, has_secret=has_address, spam_check_ready=False
        )

        assert status is expected

    @pytest.mark.parametrize(
        ("enabled", "expected"), [(True, IntegrationStatus.ON), (False, IntegrationStatus.OFF)]
    )
    def test_a_signups_integration_needs_no_secret(
        self, enabled: bool, expected: IntegrationStatus
    ) -> None:
        status = integration_status(
            enabled=enabled, preset=Preset.SIGNUPS, has_secret=False, spam_check_ready=False
        )

        assert status is expected


@pytest.mark.unit
class TestPresetMappings:
    def test_every_preset_has_a_mapping(self) -> None:
        assert set(PRESET_MAPPINGS) == set(Preset)

    def test_generic_json_reads_title_and_description(self) -> None:
        assert PRESET_MAPPINGS[Preset.GENERIC_JSON] == Mapping("{title}", "{description}", "")


@pytest.mark.unit
class TestPreview:
    def test_renders_the_three_templates(self) -> None:
        mapping = Mapping("{a}: {b}", "{c}", "{id}")

        result = preview(mapping, {"a": "A", "b": 2, "c": "C", "id": 9})

        assert result == Preview(title="A: 2", description="C", group="9", missing=())

    def test_lists_each_missing_path_once_across_templates(self) -> None:
        result = preview(Mapping("{a} {x}", "{x} {y}", "{z}"), {"a": "A"})

        assert result == Preview(title="A", description=" ", group="", missing=("x", "y", "z"))

    def test_cuts_the_title_and_the_description_to_the_task_limits(self) -> None:
        result = preview(Mapping("{t}", "{d}", ""), {"t": "x" * 300, "d": "y" * 12000})

        assert (len(result.title), len(result.description)) == (200, 10000)

    def test_the_title_is_one_line(self) -> None:
        result = preview(Mapping("{t}", "", ""), {"t": "  first\n second\tline  "})

        assert result.title == "first second line"

    def test_an_amplifying_template_keeps_memory_bounded(self) -> None:
        # K134.1 review: ~1,666 copies of a 256 KB value used to build the
        # whole 436 MB text before cutting it to the task's limits.
        mapping = Mapping("{a}" * 166, "{a}" * 1666, "{a}" * 166)
        payload = {"a": "x" * 256 * 1024}

        tracemalloc.start()
        try:
            result = preview(mapping, payload)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert peak < 5 * 1024 * 1024
        assert (len(result.title), len(result.description)) == (200, 10_000)

    def test_a_short_group_key_is_kept_as_rendered(self) -> None:
        result = preview(Mapping("t", "", "{g}"), {"g": "g" * 255})

        assert result.group == "g" * 255

    def test_a_long_group_key_is_its_hash_so_long_keys_never_collide(self) -> None:
        # K134.3: a key over 255 characters used to be cut, and two keys
        # sharing their first 255 characters became one group.
        first = preview(Mapping("t", "", "{g}"), {"g": "g" * 300 + "1"})
        second = preview(Mapping("t", "", "{g}"), {"g": "g" * 300 + "2"})

        assert first.group == "sha256:" + hashlib.sha256(("g" * 300 + "1").encode()).hexdigest()
        assert first.group != second.group
