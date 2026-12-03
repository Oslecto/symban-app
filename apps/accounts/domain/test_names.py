import pytest

from apps.accounts.domain.exceptions import InvalidPersonName
from apps.accounts.domain.names import PERSON_NAME_MAX_LENGTH, normalize_person_name


@pytest.mark.unit
class TestNormalizePersonName:
    def test_keeps_a_clean_name(self) -> None:
        assert normalize_person_name("Rita Moraes") == "Rita Moraes"

    def test_strips_and_collapses_whitespace(self) -> None:
        assert normalize_person_name("  Rita   A. \n Moraes  ") == "Rita A. Moraes"

    @pytest.mark.parametrize("name", ["", "   ", "\n\t"])
    def test_rejects_a_blank_name(self, name: str) -> None:
        with pytest.raises(InvalidPersonName, match=r"^Enter your name\.$"):
            normalize_person_name(name)

    def test_accepts_a_name_at_the_limit(self) -> None:
        name = "n" * PERSON_NAME_MAX_LENGTH

        assert normalize_person_name(name) == name

    def test_rejects_a_name_over_the_limit(self) -> None:
        with pytest.raises(InvalidPersonName, match=str(PERSON_NAME_MAX_LENGTH)):
            normalize_person_name("n" * (PERSON_NAME_MAX_LENGTH + 1))

    def test_measures_the_limit_after_collapsing_whitespace(self) -> None:
        padded = "  " + "n" * PERSON_NAME_MAX_LENGTH + "  "

        assert normalize_person_name(padded) == "n" * PERSON_NAME_MAX_LENGTH
