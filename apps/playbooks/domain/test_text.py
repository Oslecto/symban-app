import pytest

from apps.playbooks.domain.entities import Subject
from apps.playbooks.domain.exceptions import ContentTooLong
from apps.playbooks.domain.text import checked_content, normalize_content

PLAYBOOK = Subject(workspace_id=1, board_id=1)
ROLE = Subject(workspace_id=1, board_id=1, agent_id=2)


@pytest.mark.unit
class TestNormalizeContent:
    def test_turns_windows_and_old_mac_line_breaks_into_newlines(self) -> None:
        assert normalize_content("a\r\nb\rc\n") == "a\nb\nc\n"

    def test_keeps_everything_else_as_typed(self) -> None:
        assert normalize_content("  # Rules  \n\n- one\t\n") == "  # Rules  \n\n- one\t\n"


@pytest.mark.unit
class TestCheckedContent:
    def test_a_playbook_may_have_20000_characters(self) -> None:
        assert checked_content(PLAYBOOK, "x" * 20_000) == "x" * 20_000

    def test_a_playbook_over_the_limit_is_refused_with_the_limit_and_its_length(self) -> None:
        with pytest.raises(ContentTooLong) as error:
            checked_content(PLAYBOOK, "x" * 20_001)

        assert str(error.value) == "Playbook must be at most 20000 characters (got 20001)."
        assert (error.value.limit, error.value.length) == (20_000, 20_001)

    def test_a_role_may_have_10000_characters_and_no_more(self) -> None:
        assert checked_content(ROLE, "x" * 10_000) == "x" * 10_000
        with pytest.raises(ContentTooLong, match=r"^Role must be at most 10000 characters \(got"):
            checked_content(ROLE, "x" * 10_001)

    def test_counts_the_length_after_normalizing_line_breaks(self) -> None:
        # 10000 "\r\n" pairs are 20000 characters once each pair is one "\n".
        assert checked_content(PLAYBOOK, "a\r\n" * 10_000) == "a\n" * 10_000

    def test_an_empty_text_is_allowed(self) -> None:
        assert checked_content(PLAYBOOK, "") == ""
