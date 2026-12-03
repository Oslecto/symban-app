import pytest

from apps.tasks.domain.dependencies import Dependency
from apps.tasks.domain.details import TaskDetail
from apps.tasks.domain.subtasks import ParentRef, Progress, Subtask


def _detail(**fields: object) -> TaskDetail:
    base: dict[str, object] = {
        "id": 9,
        "key": "K54",
        "board_id": 1,
        "column_id": 1,
        "column_name": "To do",
        "position": 0,
        "title": "K54 — Subtasks",
        "description": "",
    }
    return TaskDetail(**{**base, **fields})  # type: ignore[arg-type]  # test builder: fields vary per test


def _sub(task_id: int, *, done: bool = False) -> Subtask:
    return Subtask(task_id, f"K54.{task_id}", f"K54.{task_id}", 1, "Doing", False, False, done)


@pytest.mark.unit
class TestSubtasksInTheModal:
    def test_a_subtask_reads_where_it_belongs(self) -> None:
        child = _detail(
            parent=ParentRef(7, "K72", "Launch", 1, "To do"),
            parent_progress=Progress(1, 3, 0),
        )

        assert child.breadcrumb == "Subtask of K72 · 1/3 done"
        assert _detail().breadcrumb == ""

    def test_the_title_shows_without_the_tasks_own_key(self) -> None:
        assert _detail(key="K54", title="K54 — Subtasks").display_title == "Subtasks"

    def test_a_parent_offers_the_move_and_groups_its_list(self) -> None:
        parent = _detail(
            subtasks=(_sub(1, done=True), _sub(2, done=True)), done_column_name="Pronto"
        )

        assert parent.all_subtasks_done is True
        assert [len(g.rows) for g in parent.subtask_groups] == [2]
        assert parent.progress_text == "Subtasks: 2 of 2 done."
        assert len(parent.progress_bar.segments) == 2
        assert _detail().progress_text == ""


@pytest.mark.unit
class TestDependencies:
    def test_blocked_while_a_dependency_is_not_done(self) -> None:
        waiting = Dependency(2, "K2", "Build", 1, "Doing", done=False)

        assert _detail(depends_on=(waiting,)).blocked is True

    def test_can_add_a_dependency_below_the_limit(self) -> None:
        done = Dependency(2, "K2", "Build", 1, "Pronto", done=True)

        assert _detail(depends_on=(done,) * 9).can_add_dependency is True
        assert _detail(depends_on=(done,) * 10).can_add_dependency is False

    def test_the_banner_names_the_open_dependencies_until_the_task_is_done(self) -> None:
        waiting = Dependency(2, "K230", "Build", 1, "Doing", done=False)

        notice = _detail(depends_on=(waiting,)).dependency_notice

        assert notice is not None
        assert notice.names == "K230"
        assert _detail(depends_on=(waiting,), done=True).dependency_notice is None
