import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import check_deferred_constraints, new_board
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks._subtask_helpers import Family, a_family
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import (
    archive_task,
    create_task,
    get_task,
    list_tasks,
    set_task_parent,
    unarchive_task,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


def _board_with(*titles: str) -> tuple[int, int, int, list[int]]:
    """A board whose first column holds `titles`: (workspace, board, column, task ids)."""
    workspace_id, board_id, (todo, _, _) = new_board()
    ids = [
        create_task.execute(workspace_id, todo, TaskData(title=t), actor=a_person()).id
        for t in titles
    ]
    return workspace_id, board_id, todo, ids


def _visible(workspace_id: int, board_id: int) -> list[tuple[str, int | None]]:
    return [(t.title, t.position) for t in list_tasks.execute(workspace_id, board_id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveTask:
    def test_hides_the_task_and_closes_the_gap_in_its_column(self) -> None:
        workspace_id, board_id, todo, (_, b, _) = _board_with("A", "B", "C")

        archived, cascaded = archive_task.execute(workspace_id, b, actor=a_person())

        check_deferred_constraints()
        assert (archived.column_id, archived.position) == (todo, None)
        assert archived.archived_at is not None
        assert cascaded == ()
        assert _visible(workspace_id, board_id) == [("A", 0), ("C", 1)]
        assert get_task.execute(workspace_id, b).archived is True

    def test_writes_an_archived_entry_by_the_actor(self) -> None:
        workspace_id, _, todo, (task_id,) = _board_with("A")
        person = a_person()

        archive_task.execute(workspace_id, task_id, actor=person)

        assert timeline(task_id)[-1] == (
            "archived",
            person,
            "",
            {"column": {"id": todo, "name": "To do"}},
        )

    def test_replay_changes_nothing_and_writes_no_second_entry(self) -> None:
        workspace_id, board_id, _, (a, _) = _board_with("A", "B")
        agent = AgentFactory.create(workspace_id=workspace_id)
        archive_task.execute(workspace_id, a, actor=Actor.agent(agent.id))
        entries = activity_count()

        again, _ = archive_task.execute(workspace_id, a, actor=Actor.agent(agent.id))

        assert again.position is None
        assert activity_count() == entries
        assert _visible(workspace_id, board_id) == [("B", 0)]

    def test_a_task_of_another_workspace_is_not_found(self) -> None:
        workspace_id, board_id, _, (task_id,) = _board_with("A")

        with pytest.raises(TaskNotFound):
            archive_task.execute(WorkspaceFactory.create().id, task_id, actor=a_person())

        assert _visible(workspace_id, board_id) == [("A", 0)]


@pytest.mark.integration
@pytest.mark.django_db
class TestUnarchiveTask:
    def test_returns_the_task_to_the_bottom_of_its_column(self) -> None:
        workspace_id, board_id, todo, (a, _, _) = _board_with("A", "B", "C")
        archive_task.execute(workspace_id, a, actor=a_person())

        restored, _ = unarchive_task.execute(workspace_id, a, actor=a_person())

        check_deferred_constraints()
        assert (restored.column_id, restored.position, restored.archived_at) == (todo, 2, None)
        assert _visible(workspace_id, board_id) == [("B", 0), ("C", 1), ("A", 2)]

    def test_writes_an_unarchived_entry_by_the_actor(self) -> None:
        workspace_id, _, todo, (task_id,) = _board_with("A")
        archive_task.execute(workspace_id, task_id, actor=a_person())
        person = a_person()

        unarchive_task.execute(workspace_id, task_id, actor=person)

        assert timeline(task_id)[-1] == (
            "unarchived",
            person,
            "",
            {"column": {"id": todo, "name": "To do"}},
        )

    def test_replay_and_a_task_on_the_board_change_nothing(self) -> None:
        workspace_id, board_id, _, (a, b) = _board_with("A", "B")
        archive_task.execute(workspace_id, a, actor=a_person())
        unarchive_task.execute(workspace_id, a, actor=a_person())
        entries = activity_count()

        unarchive_task.execute(workspace_id, a, actor=a_person())
        unarchive_task.execute(workspace_id, b, actor=a_person())

        assert activity_count() == entries
        assert _visible(workspace_id, board_id) == [("B", 0), ("A", 1)]

    def test_a_task_of_another_workspace_is_not_found(self) -> None:
        workspace_id, _, _, (task_id,) = _board_with("A")
        archive_task.execute(workspace_id, task_id, actor=a_person())

        with pytest.raises(TaskNotFound):
            unarchive_task.execute(WorkspaceFactory.create().id, task_id, actor=a_person())

        assert get_task.execute(workspace_id, task_id).archived is True


def _archived_ids(family: Family) -> set[int]:
    tasks = list_tasks.execute(family.workspace_id, family.board_id, include_archived=True)
    return {t.pk for t in tasks if t.archived_at is not None}


@pytest.mark.integration
@pytest.mark.django_db
class TestCascade:
    def test_archiving_a_parent_archives_its_subtasks_not_archived_yet(self) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)
        shipped = family.subtask("K54.2", family.done)
        before = family.subtask("K54.3", family.todo, archived=True)

        parent, cascaded = archive_task.execute(
            family.workspace_id, family.parent.pk, actor=a_person()
        )

        check_deferred_constraints()
        assert parent.archived_at is not None
        assert cascaded == (doing.pk, shipped.pk)
        assert _archived_ids(family) == {family.parent.pk, doing.pk, shipped.pk, before.pk}
        assert list_tasks.execute(family.workspace_id, family.board_id) == []

    def test_each_cascaded_subtask_gets_its_own_entry_by_the_actor(self) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)
        archiver = a_person()

        archive_task.execute(family.workspace_id, family.parent.pk, actor=archiver)

        assert timeline(doing.pk) == [
            (
                "archived",
                archiver,
                "",
                {
                    "column": {"id": family.doing.pk, "name": "Doing"},
                    "with_parent": {"id": family.parent.pk, "name": "K54"},
                },
            )
        ]

    def test_restoring_the_parent_restores_only_the_subtasks_archived_with_it(self) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)
        before = family.subtask("K54.2", family.todo, archived=True)
        archive_task.execute(family.workspace_id, family.parent.pk, actor=a_person())

        parent, cascaded = unarchive_task.execute(
            family.workspace_id, family.parent.pk, actor=a_person()
        )

        check_deferred_constraints()
        assert parent.archived_at is None
        assert cascaded == (doing.pk,)
        assert _archived_ids(family) == {before.pk}
        assert [kind for kind, *_ in timeline(doing.pk)] == ["archived", "unarchived"]
        assert timeline(doing.pk)[-1][3]["with_parent"] == {"id": family.parent.pk, "name": "K54"}

    def test_a_subtask_restored_on_its_own_is_no_longer_tied_to_the_parent(self) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)
        archive_task.execute(family.workspace_id, family.parent.pk, actor=a_person())
        unarchive_task.execute(family.workspace_id, doing.pk, actor=a_person())
        archive_task.execute(family.workspace_id, doing.pk, actor=a_person())

        _, cascaded = unarchive_task.execute(
            family.workspace_id, family.parent.pk, actor=a_person()
        )

        assert cascaded == ()
        assert doing.pk in _archived_ids(family)

    def test_a_subtask_moved_to_another_parent_stays_archived_with_the_old_one(
        self,
    ) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)
        other = TaskFactory.create(title="K55", column=family.todo)
        archive_task.execute(family.workspace_id, family.parent.pk, actor=a_person())
        set_task_parent.execute(family.workspace_id, doing.pk, other.pk, actor=a_person())

        _, cascaded = unarchive_task.execute(
            family.workspace_id, family.parent.pk, actor=a_person()
        )

        assert cascaded == ()
        assert doing.pk in _archived_ids(family)

    def test_archiving_a_subtask_leaves_its_parent_alone(self) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)

        _, cascaded = archive_task.execute(family.workspace_id, doing.pk, actor=a_person())

        assert cascaded == ()
        assert _archived_ids(family) == {doing.pk}
        assert get_task.execute(family.workspace_id, family.parent.pk).progress is not None

    def test_idempotent_archiving_the_parent_twice_archives_once(self) -> None:
        family = a_family()
        doing = family.subtask("K54.1", family.doing)
        archive_task.execute(family.workspace_id, family.parent.pk, actor=a_person())
        entries = activity_count()

        _, cascaded = archive_task.execute(family.workspace_id, family.parent.pk, actor=a_person())

        assert cascaded == ()
        assert activity_count() == entries
        assert _archived_ids(family) == {family.parent.pk, doing.pk}

    def test_idempotent_restoring_the_parent_twice_restores_once(self) -> None:
        family = a_family()
        family.subtask("K54.1", family.doing)
        archive_task.execute(family.workspace_id, family.parent.pk, actor=a_person())
        unarchive_task.execute(family.workspace_id, family.parent.pk, actor=a_person())
        entries = activity_count()

        _, cascaded = unarchive_task.execute(
            family.workspace_id, family.parent.pk, actor=a_person()
        )

        assert cascaded == ()
        assert activity_count() == entries
        assert _archived_ids(family) == set()
