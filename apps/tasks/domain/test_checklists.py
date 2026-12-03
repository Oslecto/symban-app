import pytest

from apps.tasks.domain.checklists import ChecklistItemChange, item_label, set_checklist_item
from apps.tasks.domain.exceptions import ChecklistItemChanged

pytestmark = pytest.mark.unit

DESCRIPTION = "Release:\n\n- [x] Domain\n- [ ] Use case\n\n```\n- [ ] not an item\n```\n- [X] UI"


class TestSetChecklistItem:
    def test_checks_an_item_rewriting_only_its_marker(self) -> None:
        result = set_checklist_item(DESCRIPTION, ChecklistItemChange(1, "Use case", checked=True))

        assert result == DESCRIPTION.replace("- [ ] Use case", "- [x] Use case")

    def test_unchecks_an_item_marked_with_either_x(self) -> None:
        result = set_checklist_item(DESCRIPTION, ChecklistItemChange(2, "UI", checked=False))

        assert result == DESCRIPTION.replace("- [X] UI", "- [ ] UI")

    @pytest.mark.parametrize(
        "change",
        [
            ChecklistItemChange(0, "Domain", checked=True),
            ChecklistItemChange(1, "Use case", checked=False),
            ChecklistItemChange(2, "UI", checked=True),
        ],
    )
    def test_an_item_already_in_that_state_leaves_the_text_as_is(
        self, change: ChecklistItemChange
    ) -> None:
        # What makes a replay (or a second click from a stale page) a no-op;
        # an `[X]` stays `[X]`.
        result = set_checklist_item(DESCRIPTION, change)

        assert result == DESCRIPTION

    def test_keeps_every_line_ending_and_the_rest_of_the_text(self) -> None:
        description = "a\r\n- [ ] one\r- [ ] two\x00\n- [ ] three  "

        result = set_checklist_item(description, ChecklistItemChange(2, "three  ", checked=True))

        assert result == "a\r\n- [ ] one\r- [ ] two\x00\n- [x] three  "

    def test_nested_and_quoted_items(self) -> None:
        description = "- top\n  - [ ] nested\n> 1. [ ] quoted"

        result = set_checklist_item(description, ChecklistItemChange(1, "quoted", checked=True))

        assert result == "- top\n  - [ ] nested\n> 1. [x] quoted"

    @pytest.mark.parametrize(
        "change",
        [
            ChecklistItemChange(1, "Use case (renamed)", checked=True),
            ChecklistItemChange(3, "UI", checked=True),
            ChecklistItemChange(-1, "UI", checked=True),
        ],
    )
    def test_a_stale_item_is_a_conflict(self, change: ChecklistItemChange) -> None:
        with pytest.raises(ChecklistItemChanged):
            set_checklist_item(DESCRIPTION, change)

    def test_an_item_in_a_code_block_is_not_counted(self) -> None:
        # Index 2 is "UI", after the fenced block, not the fenced line.
        with pytest.raises(ChecklistItemChanged):
            set_checklist_item(DESCRIPTION, ChecklistItemChange(2, "not an item", checked=True))


class TestItemLabel:
    def test_reads_the_words_without_the_syntax(self) -> None:
        assert item_label("see the [styleguide](/b/1/) **now**") == "see the styleguide now"

    def test_cuts_long_text_at_80_characters(self) -> None:
        label = item_label("word " * 30)

        assert label == ("word " * 16).strip()[:79] + "…"
        assert len(label) == 80

    def test_keeps_text_of_exactly_80_characters(self) -> None:
        assert item_label("a" * 80) == "a" * 80
