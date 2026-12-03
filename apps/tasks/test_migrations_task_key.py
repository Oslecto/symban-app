"""K68: tasks 0010 gives every board its key prefix and every task its key,
once, without changing a title.

Rule (card K68): a title starting with "<prefix><n> — " or
"<prefix><n>.<m> — " keeps that key (the oldest task wins a key two titles
claim); every other task gets a new number after the highest one read, in
id order.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from importlib import import_module
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("tasks", "0008_task_archived_with"), ("boards", "0009_board_id_workspace_unique")]
BACKFILLED = [("tasks", "0010_task_key_backfill")]
AFTER = [("tasks", "0011_task_key_not_null")]


def _migrate(targets: list[tuple[str, str]]) -> Any:
    """Migrate to `targets` and return the historical apps of that state.
    Any: Django's StateApps is untyped in the stubs."""
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


@pytest.fixture(autouse=True)
def _back_to_latest_schema() -> Iterator[None]:
    # These tests leave the shared test DB at an older migration; later tests
    # expect the current schema.
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


class _OldWorld:
    """Rows written with the models as they were before K68."""

    def __init__(self) -> None:
        self.apps = _migrate(BEFORE)
        self.workspace = self.model("workspaces", "Workspace").objects.create(name="Ana's")

    def model(self, app: str, name: str) -> Any:
        return self.apps.get_model(app, name)

    def board(self, name: str) -> Any:
        board = self.model("boards", "Board").objects.create(workspace=self.workspace, name=name)
        board.first_column = self.model("boards", "Column").objects.create(
            board=board, name="To do", position=0
        )
        return board

    def task(self, board: Any, title: str, created_at: datetime | None = None) -> int:
        tasks = self.model("tasks", "Task").objects
        position = tasks.filter(column=board.first_column).count()
        task = tasks.create(column=board.first_column, title=title, position=position)
        if created_at is not None:
            # auto_now_add ignores the value on create; set it afterwards.
            tasks.filter(pk=task.pk).update(created_at=created_at)
        return task.pk


def _keys(apps: Any, board_id: int) -> dict[str, str]:
    """Title → key of the board's tasks."""
    tasks = apps.get_model("tasks", "Task").objects.filter(board_id=board_id)
    return dict(tasks.values_list("title", "key"))


# transaction=True: migrations run real DDL, which cannot happen inside the
# per-test transaction the default django_db marker wraps around each test.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestTaskKeyBackfill:
    def test_each_board_gets_the_first_letter_of_its_name_as_prefix(self) -> None:
        old = _OldWorld()
        boards = [old.board(name) for name in ("Kanban IA", "Segurança — Loja Web", "2026")]

        apps = _migrate(AFTER)

        prefixes = apps.get_model("boards", "Board").objects.filter(
            pk__in=[board.pk for board in boards]
        )
        assert sorted(prefixes.values_list("name", "key_prefix")) == [
            ("2026", "T"),
            ("Kanban IA", "K"),
            ("Segurança — Loja Web", "S"),
        ]

    def test_a_title_key_is_kept_and_the_others_numbered_after_the_highest(self) -> None:
        old = _OldWorld()
        board = old.board("Kanban IA")
        old.task(board, "Untitled idea")
        old.task(board, "K7 — Seven")
        old.task(board, "K3.2 — A subtask")
        old.task(board, "K12 —no space, not a key")
        old.task(board, "Another")

        apps = _migrate(AFTER)

        assert _keys(apps, board.pk) == {
            "Untitled idea": "K8",
            "K7 — Seven": "K7",
            "K3.2 — A subtask": "K3.2",
            "K12 —no space, not a key": "K9",
            "Another": "K10",
        }
        migrated = apps.get_model("boards", "Board").objects.get(pk=board.pk)
        assert migrated.next_task_number == 11

    def test_of_two_titles_with_one_key_the_oldest_task_keeps_it(self) -> None:
        old = _OldWorld()
        board = old.board("Kanban IA")
        newer = old.task(board, "K52 — Newer", datetime(2026, 11, 6, 15, tzinfo=UTC))
        older = old.task(board, "K52 — Older", datetime(2026, 11, 6, 9, tzinfo=UTC))

        apps = _migrate(AFTER)

        tasks = apps.get_model("tasks", "Task").objects
        assert tasks.get(pk=older).key == "K52"
        assert tasks.get(pk=newer).key == "K53"

    def test_titles_of_another_prefix_get_new_numbers_in_id_order(self) -> None:
        old = _OldWorld()
        board = old.board("Segurança — Loja Web")
        for title in ("E0 — Scope", "V9 — A finding", "E1 — Next scope"):
            old.task(board, title)

        apps = _migrate(AFTER)

        assert _keys(apps, board.pk) == {
            "E0 — Scope": "S1",
            "V9 — A finding": "S2",
            "E1 — Next scope": "S3",
        }

    def test_a_parent_counts_its_children_from_their_titles(self) -> None:
        old = _OldWorld()
        board = old.board("Kanban IA")
        for title in ("K54 — Subtasks", "K54.1 — One", "K54.3 — Three", "K55 — Alone"):
            old.task(board, title)

        apps = _migrate(AFTER)

        tasks = apps.get_model("tasks", "Task").objects
        assert tasks.get(key="K54").next_child_number == 4
        assert tasks.get(key="K55").next_child_number == 1

    def test_no_title_changes(self) -> None:
        old = _OldWorld()
        board = old.board("Kanban IA")
        titles = ["K1 — One", "Two", "K1 — One again", "E0 — Scope"]
        for title in titles:
            old.task(board, title)

        apps = _migrate(AFTER)

        tasks = apps.get_model("tasks", "Task").objects.filter(board_id=board.pk).order_by("pk")
        assert list(tasks.values_list("title", flat=True)) == titles

    def test_a_task_is_on_its_columns_board(self) -> None:
        old = _OldWorld()
        boards = [old.board("Kanban IA"), old.board("Loja")]
        ids = [old.task(board, "A task") for board in boards]

        apps = _migrate(AFTER)

        tasks = apps.get_model("tasks", "Task").objects
        assert [tasks.get(pk=pk).board_id for pk in ids] == [board.pk for board in boards]

    def test_running_it_again_changes_nothing(self) -> None:
        old = _OldWorld()
        board = old.board("Kanban IA")
        old.task(board, "K4 — Four")
        old.task(board, "Plain")
        apps = _migrate(BACKFILLED)
        before = _keys(apps, board.pk)

        backfill = import_module("apps.tasks.migrations.0010_task_key_backfill")
        backfill.backfill_keys(apps, None)

        assert _keys(apps, board.pk) == before == {"K4 — Four": "K4", "Plain": "K5"}
        assert apps.get_model("boards", "Board").objects.get(pk=board.pk).next_task_number == 6

    def test_replay_after_a_rollback_gives_the_same_keys(self) -> None:
        old = _OldWorld()
        board = old.board("Kanban IA")
        old.task(board, "K4 — Four")
        old.task(board, "Plain")
        first = _keys(_migrate(AFTER), board.pk)
        _migrate(BEFORE)

        again = _keys(_migrate(AFTER), board.pk)

        assert again == first == {"K4 — Four": "K4", "Plain": "K5"}
