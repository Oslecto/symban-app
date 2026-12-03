import pytest

from apps.tasks.domain.exceptions import (
    ParentArchived,
    ParentIsASubtask,
    ParentOnAnotherBoard,
    TaskCannotBeItsOwnParent,
    TaskHasSubtasks,
)
from apps.tasks.domain.subtasks import (
    LinkEnd,
    ParentOption,
    Progress,
    Subtask,
    SubtaskState,
    archive_confirmation,
    card_list,
    check_parent,
    folded_note,
    hidden_note,
    is_top_level,
    modal_groups,
    offers_move_to_done,
    parent_options,
    progress,
    progress_bar,
    progress_sentence,
)


def _subtask(*, done: bool = False, archived: bool = False, waiting: bool = False) -> Subtask:
    return Subtask(
        id=1,
        key="K54.1",
        title="K54.1",
        column_id=2,
        column_name="Review",
        archived=archived,
        waiting=waiting,
        done=done,
    )


@pytest.mark.unit
class TestProgress:
    def test_a_task_without_subtasks_has_no_progress(self) -> None:
        assert progress([]) is None

    def test_counts_done_subtasks_against_all_of_them(self) -> None:
        subtasks = [_subtask(done=True), _subtask(done=True), _subtask()]

        assert progress(subtasks) == Progress(done=2, total=3, waiting=0)

    def test_a_done_subtask_counts_even_when_archived(self) -> None:
        assert progress([_subtask(done=True, archived=True), _subtask()]) == Progress(1, 2, 0)

    def test_an_archived_subtask_not_done_is_cancelled_and_leaves_the_total(self) -> None:
        subtasks = [_subtask(done=True), _subtask(archived=True), _subtask()]

        assert progress(subtasks) == Progress(done=1, total=2, waiting=0)

    def test_only_cancelled_subtasks_leave_a_progress_of_zero_out_of_zero(self) -> None:
        assert progress([_subtask(archived=True)]) == Progress(done=0, total=0, waiting=0)

    def test_counts_subtasks_waiting_on_a_person(self) -> None:
        subtasks = [_subtask(waiting=True), _subtask(waiting=True), _subtask()]

        assert progress(subtasks) == Progress(done=0, total=3, waiting=2)

    def test_a_done_or_cancelled_subtask_is_not_waiting(self) -> None:
        subtasks = [_subtask(done=True, waiting=True), _subtask(archived=True, waiting=True)]

        assert progress(subtasks) == Progress(done=1, total=1, waiting=0)


def _end(
    task_id: int | None = 1,
    *,
    board_id: int = 10,
    parent_id: int | None = None,
    has: bool = False,
    archived: bool = False,
) -> LinkEnd:
    return LinkEnd(
        id=task_id, board_id=board_id, parent_id=parent_id, has_subtasks=has, archived=archived
    )


@pytest.mark.unit
class TestCheckParent:
    def test_a_task_of_the_same_board_with_no_parent_can_be_the_parent(self) -> None:
        check_parent(_end(1), _end(2))

    def test_a_subtask_can_move_to_another_parent(self) -> None:
        check_parent(_end(1, parent_id=3), _end(2))

    def test_a_new_task_can_be_a_subtask(self) -> None:
        check_parent(_end(None), _end(2))

    def test_a_task_cannot_be_its_own_parent(self) -> None:
        with pytest.raises(TaskCannotBeItsOwnParent, match="its own parent"):
            check_parent(_end(1), _end(1))

    def test_the_parent_must_be_on_the_same_board(self) -> None:
        with pytest.raises(ParentOnAnotherBoard, match="same board"):
            check_parent(_end(1, board_id=10), _end(2, board_id=11))

    def test_a_subtask_cannot_be_a_parent(self) -> None:
        with pytest.raises(ParentIsASubtask, match="one level"):
            check_parent(_end(1), _end(2, parent_id=3))

    def test_a_task_with_subtasks_cannot_be_a_subtask(self) -> None:
        with pytest.raises(TaskHasSubtasks, match="one level"):
            check_parent(_end(1, has=True), _end(2))


def _row(
    task_id: int,
    *,
    position: int = 0,
    done: bool = False,
    waiting: bool = False,
    archived: bool = False,
) -> Subtask:
    return Subtask(
        id=task_id,
        key=f"K54.{task_id}",
        title=f"K54.{task_id}",
        column_id=position,
        column_name=f"Col {position}",
        archived=archived,
        waiting=waiting,
        done=done,
        column_position=position,
    )


@pytest.mark.unit
class TestStates:
    def test_done_wins_over_waiting(self) -> None:
        assert _row(1, done=True, waiting=True).state is SubtaskState.DONE

    def test_waiting_then_pending(self) -> None:
        assert (_row(1, waiting=True).state, _row(2).state) == (
            SubtaskState.WAITING,
            SubtaskState.PENDING,
        )


@pytest.mark.unit
class TestProgressBar:
    def test_up_to_ten_subtasks_one_segment_each_done_then_waiting_then_pending(self) -> None:
        subtasks = [_row(1), _row(2, waiting=True), _row(3, done=True), _row(4, archived=True)]

        bar = progress_bar(subtasks)

        assert bar.segments == (SubtaskState.DONE, SubtaskState.WAITING, SubtaskState.PENDING)
        assert (bar.done_percent, bar.waiting_percent) == (0, 0)

    def test_ten_subtasks_still_get_segments(self) -> None:
        assert len(progress_bar([_row(n) for n in range(10)]).segments) == 10

    def test_more_than_ten_is_one_continuous_bar(self) -> None:
        subtasks = [_row(n, done=n < 6) for n in range(12)] + [_row(99, waiting=True)]
        subtasks += [_row(100, archived=True)]

        bar = progress_bar(subtasks)

        assert bar.segments == ()
        assert (round(bar.done_percent, 2), round(bar.waiting_percent, 2)) == (46.15, 7.69)


@pytest.mark.unit
class TestCardList:
    def test_five_or_fewer_are_all_listed_waiting_then_nearest_done_then_done(self) -> None:
        subtasks = [
            _row(1, position=0),
            _row(2, position=3, done=True),
            _row(3, position=2),
            _row(4, position=0, waiting=True),
            _row(5, position=1, archived=True),
        ]

        listed = card_list(subtasks)

        assert [s.id for s in listed.rows] == [4, 3, 1, 2]
        assert (listed.done_hidden, listed.more_not_done, listed.total) == (0, 0, 4)
        assert listed.show_all is False

    def test_more_than_five_lists_five_not_done_and_counts_the_rest(self) -> None:
        subtasks = [_row(n, position=n % 3) for n in range(1, 8)]
        subtasks += [_row(20, position=3, done=True), _row(21, position=3, done=True)]

        listed = card_list(subtasks)

        assert [s.id for s in listed.rows] == [2, 5, 1, 4, 7]
        assert (listed.done_hidden, listed.more_not_done, listed.total) == (2, 2, 9)
        assert listed.show_all is True
        assert listed.summary == "2 done · 2 more not done"

    def test_summary_without_done_or_without_more(self) -> None:
        only_more = card_list([_row(n) for n in range(1, 8)])
        only_done = card_list([_row(n) for n in range(1, 6)] + [_row(9, done=True)])

        assert (only_more.summary, only_done.summary) == ("2 more not done", "1 done")


@pytest.mark.unit
class TestSentences:
    def test_progress_sentence(self) -> None:
        assert progress_sentence(Progress(4, 5, 1)) == "Subtasks: 4 of 5 done, 1 waiting on you."
        assert progress_sentence(Progress(0, 2, 0)) == "Subtasks: 0 of 2 done."

    def test_folded_note(self) -> None:
        assert folded_note(1) == "1 done subtask is grouped under its parent card."
        assert folded_note(3) == "3 done subtasks are grouped under their parent cards."

    def test_only_a_task_without_a_parent_is_top_level(self) -> None:
        # K82: a feature (parent card) and a standalone card have no parent.
        assert is_top_level(None) is True
        assert is_top_level(54) is False

    def test_hidden_note(self) -> None:
        assert hidden_note(1) == "1 subtask hidden"
        assert hidden_note(4) == "4 subtasks hidden"

    def test_an_archived_task_cannot_be_the_parent(self) -> None:
        with pytest.raises(ParentArchived, match="archived"):
            check_parent(_end(1), _end(2, archived=True))

    def test_an_archived_task_can_still_become_a_subtask(self) -> None:
        check_parent(_end(1, archived=True), _end(2))


@pytest.mark.unit
class TestArchiveConfirmation:
    def test_a_task_without_subtasks_needs_no_confirmation(self) -> None:
        assert archive_confirmation([]) is None

    def test_only_archived_subtasks_need_no_confirmation(self) -> None:
        assert (
            archive_confirmation([_subtask(archived=True), _subtask(done=True, archived=True)])
            is None
        )

    def test_says_how_many_subtasks_go_and_how_many_are_not_done(self) -> None:
        subtasks = [_subtask(done=True), _subtask(), _subtask(), _subtask(archived=True)]

        assert archive_confirmation(subtasks) == (
            "Archive this task and its 3 subtasks? 2 of them are not done."
        )

    def test_singular(self) -> None:
        assert archive_confirmation([_subtask()]) == (
            "Archive this task and its 1 subtask? It is not done."
        )

    def test_all_done(self) -> None:
        assert archive_confirmation([_subtask(done=True), _subtask(done=True)]) == (
            "Archive this task and its 2 subtasks? All of them are done."
        )

    def test_one_of_several_not_done(self) -> None:
        assert archive_confirmation([_subtask(done=True), _subtask()]) == (
            "Archive this task and its 2 subtasks? 1 of them is not done."
        )

    def test_a_single_done_subtask(self) -> None:
        assert archive_confirmation([_subtask(done=True)]) == (
            "Archive this task and its 1 subtask? It is done."
        )


@pytest.mark.unit
class TestModalGroups:
    def test_up_to_ten_one_flat_list_in_creation_order(self) -> None:
        subtasks = [_row(3, done=True), _row(1, waiting=True), _row(2), _row(4, archived=True)]

        [group] = modal_groups(subtasks)

        assert (group.title, group.collapsed) == ("", False)
        assert [s.id for s in group.rows] == [1, 2, 3]

    def test_more_than_ten_waiting_then_columns_nearest_to_done_then_done_collapsed(
        self,
    ) -> None:
        subtasks = [_row(n, position=0) for n in range(1, 4)]
        subtasks += [_row(n, position=1) for n in range(4, 7)]
        subtasks += [_row(7, position=1, waiting=True)]
        subtasks += [_row(n, position=2, done=True) for n in range(8, 12)]

        groups = modal_groups(subtasks)

        assert [(g.title, [s.id for s in g.rows], g.collapsed) for g in groups] == [
            ("Waiting on you", [7], False),
            ("Col 1", [4, 5, 6], False),
            ("Col 0", [1, 2, 3], False),
            ("Done", [8, 9, 10, 11], True),
        ]


@pytest.mark.unit
class TestMoveToDone:
    def test_offered_when_every_live_subtask_is_done_and_the_parent_is_not(self) -> None:
        assert offers_move_to_done(Progress(2, 2, 0), done=False) is True
        assert offers_move_to_done(Progress(2, 2, 0), done=True) is False
        assert offers_move_to_done(Progress(1, 2, 0), done=False) is False
        assert offers_move_to_done(Progress(0, 0, 0), done=False) is False
        assert offers_move_to_done(None, done=False) is False


@pytest.mark.unit
class TestParentOptions:
    def test_only_tasks_that_can_be_a_parent(self) -> None:
        board = [
            ParentOption(1, "Me"),
            ParentOption(2, "Free"),
            ParentOption(3, "A subtask", is_subtask=True),
            ParentOption(4, "Archived", archived=True),
        ]

        assert [o.id for o in parent_options(1, board)] == [2]
