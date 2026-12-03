from datetime import UTC, datetime

import pytest

from apps.playbooks.domain.diff import DiffHunk, LineChanges, LineKind
from apps.playbooks.domain.entities import (
    Document,
    Revision,
    RevisionSummary,
    RoleExcerpt,
    SaveResult,
    Subject,
    page_size,
    revision_change,
    role_excerpt,
    summarize_page,
)
from apps.tasks.domain.timeline import agent_author

AUTHOR = agent_author(4, "Kanban CEO", "indigo")
WHEN = datetime(2026, 11, 6, 13, 40, tzinfo=UTC)


def _revision(version: int, content: str, reverted_from: int | None = None) -> Revision:
    return Revision(version, content, AUTHOR, reverted_from, WHEN)


@pytest.mark.unit
class TestSubject:
    def test_a_board_playbook_has_no_agent(self) -> None:
        subject = Subject(workspace_id=3, board_id=5)

        assert (subject.label, subject.noun, subject.max_length) == ("Playbook", "playbook", 20_000)
        assert (subject.board_id, subject.agent_id) == (5, None)

    def test_an_agent_role_names_its_agent_and_its_board(self) -> None:
        subject = Subject(workspace_id=3, board_id=5, agent_id=9)

        assert (subject.label, subject.noun, subject.max_length) == ("Role", "role", 10_000)
        assert (subject.board_id, subject.agent_id) == (5, 9)

    def test_a_board_keep_running_instruction_is_its_own_document(self) -> None:
        # K438: the board's own "Keep it running" instruction, kept like the playbook.
        subject = Subject(workspace_id=3, board_id=5, document=Document.KEEP_RUNNING)

        assert (subject.label, subject.noun, subject.max_length) == (
            "Instruction",
            "instruction",
            5_000,
        )
        assert subject != Subject(workspace_id=3, board_id=5)

    def test_a_person_own_instruction_names_the_person(self) -> None:
        # K438.2: one person's instruction for the board, on top of the board's.
        subject = Subject(3, 5, document=Document.KEEP_RUNNING, person_id=7)

        assert (subject.label, subject.max_length, subject.person_id) == ("Instruction", 5_000, 7)
        assert subject != Subject(3, 5, document=Document.KEEP_RUNNING)

    def test_only_a_keep_running_instruction_has_a_person(self) -> None:
        with pytest.raises(ValueError, match="Only a Keep it running instruction"):
            Subject(3, 5, person_id=7)


@pytest.mark.unit
class TestPageSize:
    @pytest.mark.parametrize(("asked", "size"), [(None, 20), (1, 1), (50, 50), (51, 50)])
    def test_defaults_to_20_and_never_exceeds_50(self, asked: int | None, size: int) -> None:
        assert page_size(asked) == size


@pytest.mark.unit
class TestSummarizePage:
    def test_compares_each_revision_with_the_one_before_it(self) -> None:
        newest_first = [_revision(3, "a\nB\nc", 1), _revision(2, "a\nb"), _revision(1, "a")]

        summaries = summarize_page(newest_first, size=2)

        assert summaries == [
            RevisionSummary(3, AUTHOR, 1, WHEN, length=5, changes=LineChanges(2, 1)),
            RevisionSummary(2, AUTHOR, None, WHEN, length=3, changes=LineChanges(1, 0)),
        ]

    def test_the_first_version_is_compared_with_an_empty_text(self) -> None:
        summaries = summarize_page([_revision(1, "a\nb")], size=20)

        assert summaries == [RevisionSummary(1, AUTHOR, None, WHEN, 3, LineChanges(2, 0))]


@pytest.mark.unit
class TestSaveResult:
    def test_round_trips_through_the_stored_event_result(self) -> None:
        result = SaveResult(version=4, changed=True, reverted_from_version=2, created_at=WHEN)

        assert SaveResult.from_json(result.to_json()) == result

    def test_an_unchanged_empty_playbook_has_no_date(self) -> None:
        result = SaveResult(version=0, changed=False, reverted_from_version=None, created_at=None)

        assert SaveResult.from_json(result.to_json()) == result


@pytest.mark.unit
class TestRevisionChange:
    def test_diffs_the_version_against_the_text_before_it(self) -> None:
        change = revision_change(_revision(2, "a\nB"), "a\nb", current_version=3)

        assert change.hunks == (
            DiffHunk(LineKind.SAME, ("a",)),
            DiffHunk(LineKind.REMOVED, ("b",)),
            DiffHunk(LineKind.ADDED, ("B",)),
        )
        assert change.is_current is False

    def test_knows_when_it_is_the_current_version(self) -> None:
        assert revision_change(_revision(3, "a"), "", current_version=3).is_current is True


@pytest.mark.unit
class TestRoleExcerpt:
    def test_keeps_the_first_three_lines_and_says_there_is_more(self) -> None:
        assert role_excerpt("\n\n- one\n- two\n- three\n- four\n") == RoleExcerpt(
            "- one\n- two\n- three", truncated=True
        )

    def test_a_short_role_is_whole(self) -> None:
        assert role_excerpt("- one\n- two") == RoleExcerpt("- one\n- two", truncated=False)

    def test_leaves_out_the_leading_headings(self) -> None:
        # K425: the agents list strips the tags off the excerpt, so a title
        # ran into the text ("Dev Implements...").
        assert role_excerpt("# Dev\n\n## Mission\nImplements.\n- one\n- two\n- three") == (
            RoleExcerpt("Implements.\n- one\n- two", truncated=True)
        )

    def test_a_heading_not_followed_by_a_space_is_text(self) -> None:
        assert role_excerpt("#tag\nmore") == RoleExcerpt("#tag\nmore", truncated=False)

    def test_a_role_that_is_only_headings_keeps_them(self) -> None:
        assert role_excerpt("# Review\n") == RoleExcerpt("# Review", truncated=False)
