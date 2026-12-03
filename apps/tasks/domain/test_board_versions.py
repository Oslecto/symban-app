import pytest

from apps.tasks.domain.board_versions import VERSION_LENGTH, fingerprint


@pytest.mark.unit
class TestFingerprint:
    def test_is_the_same_for_the_same_parts(self) -> None:
        assert fingerprint(3, ((1, 0, 2),), "x") == fingerprint(3, ((1, 0, 2),), "x")

    def test_changes_when_any_part_changes(self) -> None:
        assert fingerprint(3, ((1, 0, 2),)) != fingerprint(3, ((1, 0, 3),))

    def test_depends_on_the_order_of_the_parts(self) -> None:
        assert fingerprint(1, 2) != fingerprint(2, 1)

    def test_is_short_lowercase_hex(self) -> None:
        version = fingerprint(1)

        assert len(version) == VERSION_LENGTH
        assert int(version, 16) >= 0
        assert version == version.lower()
