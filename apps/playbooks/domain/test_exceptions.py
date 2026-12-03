import pytest

from apps.playbooks.domain.exceptions import PlaybookChanged, RevisionNotFound


@pytest.mark.unit
class TestMessages:
    def test_a_stale_base_names_both_versions(self) -> None:
        error = PlaybookChanged("playbook", base_version=7, current_version=8)

        assert str(error) == (
            "base_version 7 is stale: the playbook is at version 8. Read it again and retry."
        )
        assert (error.base_version, error.current_version) == (7, 8)

    def test_without_a_base_it_does_not_name_one(self) -> None:
        error = PlaybookChanged("role", base_version=None, current_version=5)

        assert (
            str(error) == "The role changed while saving (now version 5). Nothing was saved: retry."
        )
        assert (error.base_version, error.current_version) == (None, 5)

    def test_a_missing_version_names_the_latest(self) -> None:
        error = RevisionNotFound(12, latest_version=9)

        assert str(error) == "Version 12 does not exist (latest is 9)."
        assert (error.version, error.latest_version) == (12, 9)
