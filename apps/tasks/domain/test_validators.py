import pytest

from apps.tasks.domain.exceptions import InvalidTaskTitle
from apps.tasks.domain.validators import (
    MAX_TASK_TITLE_LENGTH,
    normalize_task_description,
    normalize_task_title,
)


@pytest.mark.unit
class TestNormalizeTaskTitle:
    def test_collapses_whitespace_and_line_breaks(self) -> None:
        assert normalize_task_title("  Fix   login \n bug ") == "Fix login bug"

    @pytest.mark.parametrize("title", ["", "  ", "\n"])
    def test_rejects_blank_titles(self, title: str) -> None:
        with pytest.raises(InvalidTaskTitle, match=r"^Task title is required\.$"):
            normalize_task_title(title)

    def test_accepts_a_title_at_the_limit(self) -> None:
        assert normalize_task_title("x" * MAX_TASK_TITLE_LENGTH) == "x" * MAX_TASK_TITLE_LENGTH

    def test_rejects_a_title_over_the_limit(self) -> None:
        with pytest.raises(InvalidTaskTitle, match="at most 200 characters"):
            normalize_task_title("x" * (MAX_TASK_TITLE_LENGTH + 1))


@pytest.mark.unit
class TestNormalizeTaskDescription:
    def test_strips_the_ends_and_keeps_inner_line_breaks(self) -> None:
        assert normalize_task_description("\n  Steps:\n\n- one\n  ") == "Steps:\n\n- one"
