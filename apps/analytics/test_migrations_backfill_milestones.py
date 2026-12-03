"""K209: the deploy marks agents that already used MCP, and their workspaces,
as connected, so it sends no agent_connected for them."""

from collections.abc import Iterator
from typing import TYPE_CHECKING

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.models import AgentToken, ProcessedEvent
from apps.agents.usecases import generate_agent_token
from apps.analytics.models import Milestone
from apps.boards._column_helpers import new_board
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task

if TYPE_CHECKING:
    from django.db.models import QuerySet

AGENT_CONNECTED = "agent_connected"
WORKSPACE_FIRST_AGENT = "workspace_first_agent"
BEFORE = [("analytics", "0003_milestone")]
AFTER = [("analytics", "0004_backfill_milestones")]


def _migrate(targets: list[tuple[str, str]]) -> None:
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)


def _k209_milestones() -> "QuerySet[Milestone]":
    """The kinds this migration writes; the setup's agent write also claims
    K210's workspace_first_agent_write, which 0005 backfills."""
    return Milestone.objects.filter(kind__in=[AGENT_CONNECTED, WORKSPACE_FIRST_AGENT])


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
class TestBackfillMilestones:
    def test_marks_agents_that_wrote_or_used_their_token_and_their_workspaces(self) -> None:
        workspace_id, _, columns = new_board()
        # The fourth agent only exists: no write, no token used.
        wrote, used_token, replayed, _ = (
            AgentFactory.create(workspace_id=workspace_id) for _ in range(4)
        )
        create_task.execute(
            workspace_id, columns[0], TaskData(title="T"), actor=Actor.agent(wrote.id)
        )
        generate_agent_token.execute(workspace_id, used_token.id)
        AgentToken.objects.filter(agent=used_token).update(last_used_at=timezone.now())
        ProcessedEvent.objects.create(agent_id=replayed.id, event_id="e1")
        quiet_workspace_id, _, _ = new_board()
        never_used = AgentFactory.create(workspace_id=quiet_workspace_id)
        generate_agent_token.execute(quiet_workspace_id, never_used.id)
        _migrate(BEFORE)

        _migrate(AFTER)

        assert set(_k209_milestones().values_list("kind", "subject_id")) == {
            ("agent_connected", wrote.id),
            ("agent_connected", used_token.id),
            ("agent_connected", replayed.id),
            ("workspace_first_agent", workspace_id),
        }

    def test_replay_keeps_one_milestone_each(self) -> None:
        workspace_id, _, columns = new_board()
        agent = AgentFactory.create(workspace_id=workspace_id)
        create_task.execute(
            workspace_id, columns[0], TaskData(title="T"), actor=Actor.agent(agent.id)
        )
        _migrate(BEFORE)
        _migrate(AFTER)

        _migrate(BEFORE)
        _migrate(AFTER)

        assert _k209_milestones().count() == 2
