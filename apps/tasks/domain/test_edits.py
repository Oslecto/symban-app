import pytest

from apps.tasks.domain.edits import TaskEdit, task_changes
from apps.tasks.domain.exceptions import InvalidTaskTitle


@pytest.mark.unit
class TestTaskChanges:
    def test_returns_a_new_title_normalized(self) -> None:
        changes = task_changes("Old", "Notes", TaskEdit(title="  New \n title "))

        assert changes == {"title": "New title"}

    def test_returns_a_new_description_stripped_at_the_ends(self) -> None:
        changes = task_changes("Spec", "", TaskEdit(description="\n line 1\n\nline 2 \n"))

        assert changes == {"description": "line 1\n\nline 2"}

    def test_returns_both_fields_when_both_change(self) -> None:
        changes = task_changes("Old", "Old notes", TaskEdit(title="New", description="New notes"))

        assert changes == {"title": "New", "description": "New notes"}

    def test_an_empty_description_clears_it(self) -> None:
        assert task_changes("Spec", "Notes", TaskEdit(description="  ")) == {"description": ""}

    def test_leaves_out_a_field_that_ends_up_the_same(self) -> None:
        # The edit is the state the task already has once normalized: nothing
        # changes, so update_task records no "edited" entry for it (#9).
        edit = TaskEdit(title=" Spec ", description="Notes\n")

        assert task_changes("Spec", "Notes", edit) == {}

    def test_an_empty_edit_changes_nothing(self) -> None:
        assert task_changes("Spec", "Notes", TaskEdit()) == {}

    def test_rejects_a_blank_title(self) -> None:
        with pytest.raises(InvalidTaskTitle, match=r"^Task title is required\.$"):
            task_changes("Spec", "", TaskEdit(title=" "))

    def test_rejects_a_blank_title_even_when_the_description_is_valid(self) -> None:
        with pytest.raises(InvalidTaskTitle):
            task_changes("Spec", "", TaskEdit(title="", description="Fine"))
