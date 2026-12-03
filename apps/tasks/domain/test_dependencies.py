import pytest

from apps.tasks.domain.dependencies import (
    MAX_DEPENDENCIES,
    Dependency,
    DependencyEnd,
    DependencyNotice,
    DependencyOption,
    OptionGroup,
    check_dependency,
    check_move_right,
    closed_column_ids,
    dependency_change,
    dependency_ids,
    dependency_notice,
    dependency_options,
    is_blocked,
    waiting_keys,
)
from apps.tasks.domain.exceptions import (
    DependencyArchived,
    DependencyCycle,
    DependencyIsTheParent,
    DependencyOnAnotherBoard,
    TaskBlocked,
    TaskCannotDependOnItself,
    TooManyDependencies,
)


def _end(
    task_id: int, *, board_id: int = 1, parent_id: int | None = None, archived: bool = False
) -> DependencyEnd:
    return DependencyEnd(
        id=task_id, key=f"K{task_id}", board_id=board_id, parent_id=parent_id, archived=archived
    )


def _dependency(task_id: int, *, done: bool) -> Dependency:
    return Dependency(task_id, f"K{task_id}", "Title", 7, "Doing", done=done)


def _option(task_id: int, column: str, position: int, **flags: bool) -> DependencyOption:
    return DependencyOption(task_id, f"K{task_id}", "Title", column, position, **flags)


@pytest.mark.unit
class TestDependencyIds:
    def test_keeps_the_order_and_drops_repeats(self) -> None:
        assert dependency_ids([3, 1, 3, 2, 1]) == (3, 1, 2)

    def test_an_empty_list_clears(self) -> None:
        assert dependency_ids([]) == ()

    def test_accepts_the_limit(self) -> None:
        ids = list(range(1, MAX_DEPENDENCIES + 1))

        assert dependency_ids(ids) == tuple(ids)

    def test_refuses_more_than_the_limit(self) -> None:
        with pytest.raises(TooManyDependencies, match="at most 10 tasks"):
            dependency_ids(range(1, MAX_DEPENDENCIES + 2))


@pytest.mark.unit
class TestDependencyChange:
    def test_names_what_is_added_and_removed_in_order(self) -> None:
        change = dependency_change(current=[1, 2, 3], wanted=(4, 2, 5))

        assert (change.added, change.removed) == ((4, 5), (1, 3))

    def test_the_same_list_changes_nothing(self) -> None:
        change = dependency_change(current=[2, 1], wanted=(1, 2))

        assert (change.added, change.removed, bool(change)) == ((), (), False)

    def test_hidden_ones_are_neither_added_nor_removed(self) -> None:
        change = dependency_change(current=[1, 2], wanted=(2, 3, 4), hidden={1, 3})

        assert (change.added, change.removed) == ((4,), ())

    def test_a_change_is_truthy(self) -> None:
        assert dependency_change(current=[], wanted=(1,))


@pytest.mark.unit
class TestCheckDependency:
    def test_accepts_a_task_of_the_same_board(self) -> None:
        check_dependency(_end(1), _end(2), edges={})

    def test_refuses_the_task_itself(self) -> None:
        with pytest.raises(TaskCannotDependOnItself):
            check_dependency(_end(1), _end(1), edges={})

    def test_refuses_a_task_of_another_board(self) -> None:
        with pytest.raises(DependencyOnAnotherBoard):
            check_dependency(_end(1), _end(2, board_id=9), edges={})

    def test_refuses_the_own_parent(self) -> None:
        with pytest.raises(DependencyIsTheParent):
            check_dependency(_end(1, parent_id=2), _end(2), edges={})

    def test_accepts_an_own_subtask(self) -> None:
        check_dependency(_end(2), _end(1, parent_id=2), edges={})

    def test_refuses_an_archived_task(self) -> None:
        with pytest.raises(DependencyArchived, match="K2 is archived"):
            check_dependency(_end(1), _end(2, archived=True), {})

    def test_refuses_a_direct_cycle(self) -> None:
        with pytest.raises(DependencyCycle, match="K2 already depends on K1"):
            check_dependency(_end(1), _end(2), edges={2: {1}})

    def test_refuses_a_cycle_through_a_chain(self) -> None:
        edges = {2: {3}, 3: {4}, 4: {1}}

        with pytest.raises(DependencyCycle, match="K2 already depends on K1"):
            check_dependency(_end(1), _end(2), edges=edges)

    def test_accepts_a_chain_that_does_not_come_back(self) -> None:
        # A diamond and a loop elsewhere on the board are not this task's cycle.
        edges = {2: {3, 4}, 3: {5}, 4: {5}, 6: {7}, 7: {6}}

        check_dependency(_end(1), _end(2), edges=edges)


@pytest.mark.unit
class TestIsBlocked:
    def test_no_dependency_is_not_blocked(self) -> None:
        assert is_blocked(()) is False

    def test_one_not_done_blocks(self) -> None:
        assert is_blocked((_dependency(1, done=True), _dependency(2, done=False))) is True

    def test_all_done_does_not_block(self) -> None:
        assert is_blocked((_dependency(1, done=True),)) is False


@pytest.mark.unit
class TestWaitingKeys:
    def test_names_the_dependencies_not_done_in_the_order_added(self) -> None:
        dependencies = (
            _dependency(3, done=False),
            _dependency(1, done=True),
            _dependency(2, done=False),
        )

        assert waiting_keys(dependencies) == ("K3", "K2")

    def test_is_empty_once_every_dependency_is_done(self) -> None:
        assert waiting_keys((_dependency(1, done=True),)) == ()


@pytest.mark.unit
class TestDependencyNotice:
    def test_none_without_dependencies(self) -> None:
        assert dependency_notice((), done=False) is None

    def test_none_once_the_task_itself_is_done(self) -> None:
        assert dependency_notice((_dependency(1, done=False),), done=True) is None

    def test_one_open_dependency_blocks(self) -> None:
        notice = dependency_notice((_dependency(230, done=False),), done=False)

        assert notice == DependencyNotice(keys=("K230",), done_count=0, total=1)
        assert (notice.chip, notice.names, notice.several) == ("Blocked by K230", "K230", False)

    def test_with_two_or_more_the_chip_counts_the_done(self) -> None:
        dependencies = (_dependency(230, done=True), _dependency(231, done=False))

        notice = dependency_notice(dependencies, done=False)

        assert notice is not None
        assert notice.keys == ("K231",)
        assert notice.chip == "Blocked by K231 · 1/2 done"

    def test_names_every_open_one(self) -> None:
        dependencies = (_dependency(230, done=False), _dependency(231, done=False))

        notice = dependency_notice(dependencies, done=False)

        assert notice is not None
        assert (notice.chip, notice.several) == ("Blocked by K230, K231 · 0/2 done", True)

    def test_none_once_every_dependency_is_done(self) -> None:
        # K288: nothing to say once they are all done, as without any.
        dependencies = (_dependency(230, done=True), _dependency(231, done=True))

        assert dependency_notice(dependencies, done=False) is None


@pytest.mark.unit
class TestDependencyOptions:
    def test_groups_the_board_by_column_left_to_right(self) -> None:
        board = [_option(3, "Doing", 1), _option(2, "To do", 0), _option(4, "Doing", 1)]

        groups = dependency_options(_end(1), current_ids=[], board=board)

        assert groups == (
            OptionGroup("To do", (board[1],)),
            OptionGroup("Doing", (board[0], board[2])),
        )

    def test_leaves_out_itself_its_parent_the_done_archived_and_current(self) -> None:
        board = [
            _option(1, "To do", 0),
            _option(2, "To do", 0),
            _option(3, "To do", 0),
            _option(4, "Pronto", 2, done=True),
            _option(5, "To do", 0, archived=True),
            _option(6, "To do", 0),
        ]

        groups = dependency_options(_end(1, parent_id=2), current_ids=[3], board=board)

        assert groups == (OptionGroup("To do", (board[5],)),)


@pytest.mark.unit
class TestCheckMoveRight:
    def test_no_dependency_moves(self) -> None:
        check_move_right("K231", (), "Pronto")

    def test_all_done_moves(self) -> None:
        check_move_right("K231", (_dependency(230, done=True),), "Pronto")

    def test_one_not_done_refuses_with_what_to_do(self) -> None:
        with pytest.raises(TaskBlocked) as refused:
            check_move_right("K231", (_dependency(230, done=False),), "Pronto")

        assert str(refused.value) == (
            "K231 is blocked by K230. It can move right once K230 reaches Pronto, "
            "or after the dependency is removed (set_task_dependencies)."
        )

    def test_names_only_those_not_done(self) -> None:
        dependencies = (
            _dependency(230, done=False),
            _dependency(232, done=True),
            _dependency(233, done=False),
        )

        with pytest.raises(TaskBlocked) as refused:
            check_move_right("K231", dependencies, "Pronto")

        assert str(refused.value) == (
            "K231 is blocked by K230, K233. It can move right once K230, K233 reach Pronto, "
            "or after the dependencies are removed (set_task_dependencies)."
        )


@pytest.mark.unit
class TestClosedColumnIds:
    def test_a_blocked_task_closes_the_columns_to_its_right(self) -> None:
        closed = closed_column_ids([10, 11, 12, 13], 11, (_dependency(230, done=False),))

        assert closed == frozenset({12, 13})

    def test_a_task_not_blocked_closes_nothing(self) -> None:
        closed = closed_column_ids([10, 11, 12], 10, (_dependency(230, done=True),))

        assert closed == frozenset()

    def test_a_blocked_task_in_the_last_column_closes_nothing(self) -> None:
        closed = closed_column_ids([10, 11, 12], 12, (_dependency(230, done=False),))

        assert closed == frozenset()
