"""K65: ProcessedEvent gains the `workspace_token` owner. The migration is
additive: rows written before it (owned by an agent) stay valid, and their
replays are still recognised."""

from collections.abc import Iterator
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.agents.domain.events import agent_event
from apps.agents.gateways import event_gateway
from apps.agents.models import ProcessedEvent

BEFORE = [("agents", "0012_agents_per_board"), ("boards", "0010_board_key_prefix")]
# The latest schema, not 0013: the gateway below queries the current model,
# whose `action` column (K431) came later. Old rows stay replayable there too.
AFTER = [("agents", "0018_processed_event_action")]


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


@pytest.mark.integration
# transaction=True: migrations run real DDL, which cannot happen inside the
# per-test transaction the default django_db marker wraps around each test.
@pytest.mark.django_db(transaction=True)
def test_rows_written_before_the_migration_stay_valid_and_replayable() -> None:
    apps = _migrate(BEFORE)
    workspace = apps.get_model("workspaces", "Workspace").objects.create(name="Ana's")
    board = apps.get_model("boards", "Board").objects.create(
        workspace=workspace, name="Board", key_prefix="B"
    )
    agent = apps.get_model("agents", "Agent").objects.create(
        workspace=workspace, board=board, name="Coder", color="indigo"
    )
    apps.get_model("agents", "ProcessedEvent").objects.create(
        agent=agent, event_id="old-1", result={"task_id": 9}
    )

    _migrate(AFTER)

    row = ProcessedEvent.objects.get()
    assert (row.agent_id, row.workspace_token_id, row.event_id, row.result) == (
        agent.pk,
        None,
        "old-1",
        {"task_id": 9},
    )
    assert event_gateway.claim(agent_event(agent.pk, "old-1"), "create_task") is False
    assert event_gateway.get_result(agent_event(agent.pk, "old-1")) == {"task_id": 9}
    assert ProcessedEvent.objects.count() == 1
