from collections.abc import Iterator

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("boards", "0001_initial"), ("workspaces", "0001_initial")]
AFTER = [("boards", "0003_board_workspace_not_null")]
# Only 0003 unapplied: the workspace column (0002) stays, so boards keep their
# workspace across the rollback.
WITHOUT_0003 = [("boards", "0002_board_workspace_backfill")]
CASE_SENSITIVE = [("boards", "0003_board_workspace_not_null")]
CASE_INSENSITIVE = [("boards", "0004_board_name_unique_ci_per_workspace")]


def _migrate(targets: list[tuple[str, str]]) -> MigrationExecutor:
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return MigrationExecutor(connection)


@pytest.fixture(autouse=True)
def _back_to_latest_schema() -> Iterator[None]:
    # These tests leave the shared test DB at an older migration; later tests
    # expect the current schema.
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


# transaction=True: migrations run real DDL, which cannot happen inside the
# per-test transaction the default django_db marker wraps around each test.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestBoardWorkspaceBackfill:
    def test_moves_existing_boards_into_a_default_workspace(self) -> None:
        old_apps = _migrate(BEFORE).loader.project_state(BEFORE).apps
        old_apps.get_model("boards", "Board").objects.create(name="Backlog")

        new_apps = _migrate(AFTER).loader.project_state(AFTER).apps

        board = new_apps.get_model("boards", "Board").objects.get(name="Backlog")
        assert board.workspace.name == "Default workspace"

    def test_creates_no_workspace_when_there_are_no_boards(self) -> None:
        _migrate(BEFORE)

        new_apps = _migrate(AFTER).loader.project_state(AFTER).apps

        assert new_apps.get_model("workspaces", "Workspace").objects.count() == 0

    def test_replay_after_a_rollback_reuses_the_default_workspace(self) -> None:
        # Unapplying 0002 drops the column but keeps the workspace row; the
        # second run must not create another "Default workspace".
        old_apps = _migrate(BEFORE).loader.project_state(BEFORE).apps
        old_apps.get_model("boards", "Board").objects.create(name="Backlog")
        _migrate(AFTER)
        _migrate(BEFORE)

        new_apps = _migrate(AFTER).loader.project_state(AFTER).apps

        workspaces = new_apps.get_model("workspaces", "Workspace").objects.all()
        assert [workspace.name for workspace in workspaces] == ["Default workspace"]
        board = new_apps.get_model("boards", "Board").objects.get(name="Backlog")
        assert board.workspace_id == workspaces[0].pk

    def test_rollback_keeps_the_same_name_in_two_workspaces(self) -> None:
        # Unapplying 0003 must not recreate the global unique on name: two
        # workspaces may legitimately each have a "Backlog" by then.
        new_apps = _migrate(AFTER).loader.project_state(AFTER).apps
        Workspace = new_apps.get_model("workspaces", "Workspace")
        Board = new_apps.get_model("boards", "Board")
        for workspace_name in ("Ana's", "Bruno's"):
            Board.objects.create(
                workspace=Workspace.objects.create(name=workspace_name), name="Backlog"
            )

        old_apps = _migrate(WITHOUT_0003).loader.project_state(WITHOUT_0003).apps

        names = old_apps.get_model("boards", "Board").objects.values_list("name", flat=True)
        assert list(names) == ["Backlog", "Backlog"]

    def test_reapplies_after_a_rollback_with_the_same_name_in_two_workspaces(self) -> None:
        # Forward again after that rollback: the global unique is already
        # gone, so dropping it must not fail, and the per-workspace one is back.
        new_apps = _migrate(AFTER).loader.project_state(AFTER).apps
        Workspace = new_apps.get_model("workspaces", "Workspace")
        Board = new_apps.get_model("boards", "Board")
        workspaces = [Workspace.objects.create(name=name) for name in ("Ana's", "Bruno's")]
        for workspace in workspaces:
            Board.objects.create(workspace=workspace, name="Backlog")
        _migrate(WITHOUT_0003)

        new_apps = _migrate(AFTER).loader.project_state(AFTER).apps

        Board = new_apps.get_model("boards", "Board")
        assert Board.objects.filter(name="Backlog").count() == 2
        with pytest.raises(IntegrityError), transaction.atomic():
            Board.objects.create(workspace_id=workspaces[0].pk, name="Backlog")


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestBoardNameCaseInsensitivePerWorkspace:
    def test_renames_case_variants_in_one_workspace_before_adding_the_constraint(
        self,
    ) -> None:
        # Legacy boards were unique globally but case-sensitively, and 0002 put
        # them all in one workspace: "Backlog" and "backlog" can sit together.
        old_apps = _migrate(CASE_SENSITIVE).loader.project_state(CASE_SENSITIVE).apps
        workspace = old_apps.get_model("workspaces", "Workspace").objects.create(name="Default")
        Board = old_apps.get_model("boards", "Board")
        for name in ("Backlog", "backlog", "BACKLOG", "Backlog (2)", "Done"):
            Board.objects.create(workspace=workspace, name=name)

        new_apps = _migrate(CASE_INSENSITIVE).loader.project_state(CASE_INSENSITIVE).apps

        names = new_apps.get_model("boards", "Board").objects.order_by("pk")
        assert [board.name for board in names] == [
            "Backlog",
            "backlog (3)",
            "BACKLOG (4)",
            "Backlog (2)",
            "Done",
        ]

    def test_keeps_the_suffixed_name_within_the_column_limit(self) -> None:
        old_apps = _migrate(CASE_SENSITIVE).loader.project_state(CASE_SENSITIVE).apps
        workspace = old_apps.get_model("workspaces", "Workspace").objects.create(name="Default")
        Board = old_apps.get_model("boards", "Board")
        for name in ("x" * 80, "X" * 80):
            Board.objects.create(workspace=workspace, name=name)

        new_apps = _migrate(CASE_INSENSITIVE).loader.project_state(CASE_INSENSITIVE).apps

        renamed = new_apps.get_model("boards", "Board").objects.order_by("pk").last()
        assert renamed.name == "X" * 76 + " (2)"

    def test_rejects_a_case_variant_in_the_same_workspace(self) -> None:
        new_apps = _migrate(CASE_INSENSITIVE).loader.project_state(CASE_INSENSITIVE).apps
        Workspace = new_apps.get_model("workspaces", "Workspace")
        Board = new_apps.get_model("boards", "Board")
        workspace = Workspace.objects.create(name="Ana's")
        Board.objects.create(workspace=workspace, name="Backlog")
        Board.objects.create(workspace=Workspace.objects.create(name="Bruno's"), name="backlog")

        with pytest.raises(IntegrityError), transaction.atomic():
            Board.objects.create(workspace=workspace, name="BACKLOG")

    def test_rollback_restores_only_the_case_sensitive_per_workspace_constraint(
        self,
    ) -> None:
        # Data valid case-insensitively is valid case-sensitively, so the
        # reverse cannot fail; and it must not bring back the global unique.
        new_apps = _migrate(CASE_INSENSITIVE).loader.project_state(CASE_INSENSITIVE).apps
        Workspace = new_apps.get_model("workspaces", "Workspace")
        Board = new_apps.get_model("boards", "Board")
        workspaces = [Workspace.objects.create(name=name) for name in ("Ana's", "Bruno's")]
        for workspace in workspaces:
            Board.objects.create(workspace=workspace, name="Backlog")

        old_apps = _migrate(CASE_SENSITIVE).loader.project_state(CASE_SENSITIVE).apps

        Board = old_apps.get_model("boards", "Board")
        Board.objects.create(workspace_id=workspaces[0].pk, name="backlog")
        assert Board.objects.filter(name__iexact="backlog").count() == 3
        with pytest.raises(IntegrityError), transaction.atomic():
            Board.objects.create(workspace_id=workspaces[0].pk, name="Backlog")


WITHOUT_COLUMNS = [("boards", "0004_board_name_unique_ci_per_workspace")]
WITH_DEFAULT_COLUMNS = [("boards", "0006_column_default_backfill")]
WITHOUT_BACKFILL = [("boards", "0005_column")]


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestColumnDefaultBackfill:
    def test_gives_existing_boards_the_default_columns(self) -> None:
        old_apps = _migrate(WITHOUT_COLUMNS).loader.project_state(WITHOUT_COLUMNS).apps
        workspace = old_apps.get_model("workspaces", "Workspace").objects.create(name="Ana's")
        Board = old_apps.get_model("boards", "Board")
        for name in ("Dev", "Sales"):
            Board.objects.create(workspace=workspace, name=name)

        new_apps = _migrate(WITH_DEFAULT_COLUMNS).loader.project_state(WITH_DEFAULT_COLUMNS).apps

        Column = new_apps.get_model("boards", "Column")
        rows = Column.objects.order_by("board__name", "position")
        assert [(c.board.name, c.name, c.position) for c in rows] == [
            ("Dev", "To do", 0),
            ("Dev", "Doing", 1),
            ("Dev", "Done", 2),
            ("Sales", "To do", 0),
            ("Sales", "Doing", 1),
            ("Sales", "Done", 2),
        ]

    def test_replay_after_a_rollback_adds_nothing(self) -> None:
        old_apps = _migrate(WITHOUT_COLUMNS).loader.project_state(WITHOUT_COLUMNS).apps
        workspace = old_apps.get_model("workspaces", "Workspace").objects.create(name="Ana's")
        old_apps.get_model("boards", "Board").objects.create(workspace=workspace, name="Dev")
        _migrate(WITH_DEFAULT_COLUMNS)
        _migrate(WITHOUT_BACKFILL)

        new_apps = _migrate(WITH_DEFAULT_COLUMNS).loader.project_state(WITH_DEFAULT_COLUMNS).apps

        assert new_apps.get_model("boards", "Column").objects.count() == 3

    def test_rollback_drops_the_columns_table(self) -> None:
        _migrate(WITH_DEFAULT_COLUMNS)

        _migrate(WITHOUT_COLUMNS)

        assert "boards_column" not in connection.introspection.table_names()
