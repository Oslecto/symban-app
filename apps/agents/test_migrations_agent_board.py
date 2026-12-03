"""K57.1: every agent and every playbook version lands on a board.

Rule (card K57): an agent goes to the one board where it has assignments or
timeline entries; with none, or with more than one, to the workspace's
oldest board. Playbook versions go to the oldest board; a role goes with its
agent.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [
    ("agents", "0008_revision"),
    ("playbooks", "0001_initial"),
    ("tasks", "0008_task_archived_with"),
    # K68: boards keep the key prefix the DB requires.
    ("boards", "0010_board_key_prefix"),
]
AFTER = [("agents", "0011_agent_board_not_null"), ("playbooks", "0004_playbook_board_not_null")]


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
    """Rows written with the models as they were before K57.1."""

    def __init__(self) -> None:
        self.apps = _migrate(BEFORE)
        self.workspace = self.model("workspaces", "Workspace").objects.create(name="Ana's")
        self.user = self.model("auth", "User").objects.create(username="ana")

    def model(self, app: str, name: str) -> Any:
        return self.apps.get_model(app, name)

    def board(self, name: str, created_at: datetime) -> Any:
        board = self.model("boards", "Board").objects.create(
            workspace=self.workspace, name=name, key_prefix="B"
        )
        # auto_now_add ignores the value on create; set it afterwards.
        self.model("boards", "Board").objects.filter(pk=board.pk).update(created_at=created_at)
        return board

    def task(self, board: Any) -> Any:
        column = self.model("boards", "Column").objects.create(
            board=board, name="To do", position=board.columns.count()
        )
        return self.model("tasks", "Task").objects.create(column=column, title="T", position=0)

    def agent(self, name: str) -> Any:
        return self.model("agents", "Agent").objects.create(
            workspace=self.workspace, name=name, color="indigo"
        )

    def assign(self, agent: Any, board: Any) -> None:
        self.model("tasks", "TaskAssignee").objects.create(task=self.task(board), agent=agent)

    def comment(self, agent: Any, board: Any) -> None:
        self.model("tasks", "Activity").objects.create(
            task=self.task(board), kind="comment", actor_kind="agent", actor_agent=agent
        )

    def revision(self, version: int, agent: Any = None) -> None:
        self.model("playbooks", "PlaybookRevision").objects.create(
            workspace=self.workspace,
            agent=agent,
            version=version,
            content=f"v{version}",
            actor_kind="person",
            actor_person=self.user,
        )


OLD = datetime(2026, 1, 1, tzinfo=UTC)
NEW = datetime(2026, 6, 1, tzinfo=UTC)


def _agent_boards(apps: Any) -> dict[str, str]:
    agents = apps.get_model("agents", "Agent").objects.select_related("board")
    return {agent.name: agent.board.name for agent in agents}


def _revision_boards(apps: Any) -> list[tuple[str, int, str]]:
    rows = apps.get_model("playbooks", "PlaybookRevision").objects.select_related("agent", "board")
    return sorted(
        (row.agent.name if row.agent else "playbook", row.version, row.board.name) for row in rows
    )


def _seed() -> _OldWorld:
    """Board "Kanban IA" (oldest) and "Security", and an agent per case."""
    world = _OldWorld()
    kanban = world.board("Kanban IA", OLD)
    security = world.board("Security", NEW)
    world.assign(world.agent("Dev"), kanban)
    world.assign(world.agent("Scanner"), security)
    world.comment(world.agent("Auditor"), security)
    world.agent("Idle")
    both = world.agent("Claude")
    world.assign(both, security)
    world.comment(both, kanban)
    for version in (1, 2, 3, 4):
        world.revision(version)
    world.revision(1, agent=both)
    return world


# transaction=True: migrations run real DDL, which cannot happen inside the
# per-test transaction the default django_db marker wraps around each test.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestAgentBoardBackfill:
    def test_puts_each_agent_on_its_board_or_the_oldest(self) -> None:
        _seed()

        apps = _migrate(AFTER)

        assert _agent_boards(apps) == {
            "Dev": "Kanban IA",  # assignments on one board
            "Scanner": "Security",  # assignments on one board
            "Auditor": "Security",  # timeline entries on one board
            "Idle": "Kanban IA",  # nothing: the oldest board
            "Claude": "Kanban IA",  # both boards: the oldest board
        }

    def test_puts_the_playbook_on_the_oldest_board_and_roles_with_their_agent(self) -> None:
        world = _seed()
        scanner = world.model("agents", "Agent").objects.get(name="Scanner")
        world.revision(1, agent=scanner)

        apps = _migrate(AFTER)

        assert _revision_boards(apps) == [
            ("Claude", 1, "Kanban IA"),
            ("Scanner", 1, "Security"),
            ("playbook", 1, "Kanban IA"),
            ("playbook", 2, "Kanban IA"),
            ("playbook", 3, "Kanban IA"),
            ("playbook", 4, "Kanban IA"),
        ]

    def test_leaves_a_workspace_without_agents_or_playbook_alone(self) -> None:
        # A personal workspace is born without boards; with nothing to place
        # the migration has nothing to refuse.
        _OldWorld()

        apps = _migrate(AFTER)

        assert apps.get_model("agents", "Agent").objects.count() == 0

    def test_refuses_an_agent_in_a_workspace_without_boards(self) -> None:
        world = _OldWorld()
        world.agent("Orphan")

        with pytest.raises(RuntimeError, match="has no board"):
            _migrate(AFTER)

        # Nothing changed: the agent is still there, without a board column.
        world.model("agents", "Agent").objects.all().delete()

    def test_refuses_a_playbook_in_a_workspace_without_boards(self) -> None:
        world = _OldWorld()
        world.revision(1)

        with pytest.raises(RuntimeError, match="has no board"):
            _migrate(AFTER)

        world.model("playbooks", "PlaybookRevision").objects.all().delete()

    def test_idempotent_after_a_rollback_lands_on_the_same_boards(self) -> None:
        _seed()
        first = _migrate(AFTER)
        expected = (_agent_boards(first), _revision_boards(first))

        _migrate(BEFORE)
        again = _migrate(AFTER)

        assert (_agent_boards(again), _revision_boards(again)) == expected

    def test_rollback_keeps_every_agent_and_version(self) -> None:
        _seed()
        _migrate(AFTER)

        old = _migrate(BEFORE)

        assert old.get_model("agents", "Agent").objects.count() == 5
        assert old.get_model("playbooks", "PlaybookRevision").objects.count() == 5


BEFORE_K573 = [("agents", "0011_agent_board_not_null")]
K573 = [("agents", "0012_agents_per_board")]


def _constraints(table: str) -> set[str]:
    with connection.cursor() as cursor:
        return set(connection.introspection.get_constraints(cursor, table))


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestAgentsPerBoardMigration:
    """K57.3: names unique per board only, and the board-in-workspace key."""

    def test_forward_swaps_the_name_rule_and_adds_the_board_key(self) -> None:
        _migrate(BEFORE_K573)
        before = _constraints("agents_agent")

        _migrate(K573)
        after = _constraints("agents_agent")

        assert "unique_agent_name_ci_per_workspace" in before
        assert "agent_board_in_its_workspace" not in before
        assert "unique_agent_name_ci_per_workspace" not in after
        assert "agent_board_in_its_workspace" in after

    def test_rollback_restores_the_old_rules_and_replays(self) -> None:
        _migrate(K573)

        _migrate(BEFORE_K573)
        rolled_back = _constraints("agents_agent")
        _migrate(K573)

        assert "unique_agent_name_ci_per_workspace" in rolled_back
        assert "agent_board_in_its_workspace" not in rolled_back
        assert "agent_board_in_its_workspace" in _constraints("agents_agent")
