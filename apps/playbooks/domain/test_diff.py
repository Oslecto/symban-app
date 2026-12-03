import pytest

from apps.playbooks.domain.diff import DiffHunk, LineChanges, LineKind, diff_hunks, line_changes


@pytest.mark.unit
class TestLineChanges:
    def test_the_first_version_adds_every_line(self) -> None:
        assert line_changes("", "# Rules\n- one\n- two\n") == LineChanges(added=3, removed=0)

    def test_clearing_removes_every_line(self) -> None:
        assert line_changes("a\nb\n", "") == LineChanges(added=0, removed=2)

    def test_an_edited_line_is_one_removed_and_one_added(self) -> None:
        before = "# Rules\n- one\n- two\n"
        after = "# Rules\n- ONE\n- two\n- three\n"

        assert line_changes(before, after) == LineChanges(added=2, removed=1)

    def test_the_same_text_changes_nothing(self) -> None:
        assert line_changes("a\nb", "a\nb") == LineChanges(added=0, removed=0)


@pytest.mark.unit
class TestDiffHunks:
    def test_an_edit_is_the_removed_lines_then_the_added_ones_in_reading_order(self) -> None:
        before = "# Rules\n- one\n- two\n"
        after = "# Rules\n- ONE\n- two\n- three\n"

        assert diff_hunks(before, after) == [
            DiffHunk(LineKind.SAME, ("# Rules",)),
            DiffHunk(LineKind.REMOVED, ("- one",)),
            DiffHunk(LineKind.ADDED, ("- ONE",)),
            DiffHunk(LineKind.SAME, ("- two",)),
            DiffHunk(LineKind.ADDED, ("- three",)),
        ]

    def test_a_first_version_is_one_added_run(self) -> None:
        assert diff_hunks("", "a\nb") == [DiffHunk(LineKind.ADDED, ("a", "b"))]

    def test_a_cleared_text_is_one_removed_run(self) -> None:
        assert diff_hunks("a\nb", "") == [DiffHunk(LineKind.REMOVED, ("a", "b"))]
