import pytest

from apps.accounts.domain.passwords import NULL_CHARACTERS, password_input_problem

# Signup, reset and login accept these. A change must not invent a rule they
# do not have (approval #94).
_ACCEPTED = [
    "river-lantern-42",
    "",
    "river\tlantern",
    "river\x1blantern",
    "river\u200dlantern",  # ZWJ, as in an emoji sequence
    "river\u200clantern",  # ZWNJ
    "river\u00adlantern",  # soft hyphen
    "k" * 5000,
]


@pytest.mark.unit
class TestPasswordInputProblem:
    @pytest.mark.parametrize("value", _ACCEPTED)
    def test_only_a_nul_is_malformed(self, value: str) -> None:
        assert password_input_problem(value) is None

    def test_a_nul_is_refused_without_quoting_it(self) -> None:
        problem = password_input_problem("river\x00lantern")

        assert problem == NULL_CHARACTERS
        assert problem is not None
        assert "river" not in problem
