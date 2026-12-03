"""K70: 0012 backfills when each agent's status last changed on a task."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

# After K68 (tasks 0009-0011: card keys).
BEFORE = [("tasks", "0011_task_key_not_null"), ("agents", "0012_agents_per_board")]
AFTER = [("tasks", "0012_taskassignee_agent_status_changed_at")]

ASSIGNED = datetime(2026, 11, 6, 13, 0, tzinfo=UTC)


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


class OldBoard:
    """One task with one agent assigned at ASSIGNED, in the schema before 0012."""

    def __init__(self, apps: Any) -> None:
        self.apps = apps
        workspace = apps.get_model("workspaces", "Workspace").objects.create(name="W")
        board = apps.get_model("boards", "Board").objects.create(
            workspace=workspace, name="B", key_prefix="K"
        )
        column = apps.get_model("boards", "Column").objects.create(
            board=board, name="Doing", position=0
        )
        self.task = apps.get_model("tasks", "Task").objects.create(
            board=board, column=column, key="K62", title="K62", position=0
        )
        self.agent = self.new_agent(workspace, board, "Dev")
        self.other = self.new_agent(workspace, board, "Design")
        assignees = apps.get_model("tasks", "TaskAssignee").objects
        self.row = assignees.create(task=self.task, agent=self.agent, agent_status="working")
        assignees.filter(pk=self.row.pk).update(assigned_at=ASSIGNED)

    def new_agent(self, workspace: Any, board: Any, name: str) -> Any:
        return self.apps.get_model("agents", "Agent").objects.create(
            workspace=workspace, board=board, name=name, color="blue"
        )

    def status_changed(self, agent: Any, at: datetime, task: Any = None) -> None:
        entry = self.apps.get_model("tasks", "Activity").objects.create(
            task=task or self.task,
            kind="status_changed",
            actor_kind="agent",
            actor_agent=agent,
            payload={"agent": {"id": agent.pk, "name": agent.name}, "to": "working"},
        )
        type(entry).objects.filter(pk=entry.pk).update(created_at=at)


def changed_at(apps: Any, row_id: int) -> datetime | None:
    value: datetime | None = (
        apps.get_model("tasks", "TaskAssignee").objects.get(pk=row_id).agent_status_changed_at
    )
    return value


# transaction=True: migrations run real DDL, which cannot happen inside the
# per-test transaction the default django_db marker wraps around each test.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestAgentStatusChangedAtBackfill:
    def test_takes_the_agents_newest_status_change_on_that_task(self) -> None:
        old = OldBoard(_migrate(BEFORE))
        old.status_changed(old.agent, datetime(2026, 11, 6, 14, 0, tzinfo=UTC))
        old.status_changed(old.agent, datetime(2026, 11, 6, 14, 2, tzinfo=UTC))

        new_apps = _migrate(AFTER)

        assert changed_at(new_apps, old.row.pk) == datetime(2026, 11, 6, 14, 2, tzinfo=UTC)

    def test_ignores_other_agents_and_other_tasks(self) -> None:
        old = OldBoard(_migrate(BEFORE))
        later = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)
        old.status_changed(old.other, later)
        other_task = type(old.task).objects.create(
            board=old.task.board, column=old.task.column, key="K63", title="X", position=1
        )
        old.status_changed(old.agent, later, task=other_task)

        new_apps = _migrate(AFTER)

        assert changed_at(new_apps, old.row.pk) is None

    def test_ignores_changes_from_before_a_reassignment(self) -> None:
        # The status restarts at "none" when an agent is assigned again.
        old = OldBoard(_migrate(BEFORE))
        old.status_changed(old.agent, datetime(2026, 11, 6, 12, 0, tzinfo=UTC))

        new_apps = _migrate(AFTER)

        assert changed_at(new_apps, old.row.pk) is None
