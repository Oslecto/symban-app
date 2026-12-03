"""K210: the deploy marks the workspaces where an agent already wrote on a
card, so their next agent write is not "the first"."""

from collections.abc import Iterator

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.analytics.models import Milestone
from apps.boards._column_helpers import new_board
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import a_person

BEFORE = [("analytics", "0004_backfill_milestones")]
AFTER = [("analytics", "0005_backfill_first_agent_writes")]
KIND = "workspace_first_agent_write"


def _migrate(targets: list[tuple[str, str]]) -> None:
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)


@pytest.fixture(autouse=True)
def _back_to_latest_schema() -> Iterator[None]:
    # These tests leave the shared test DB at an older migration; later tests
    # expect the current schema.
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _first_writes() -> set[int]:
    return set(Milestone.objects.filter(kind=KIND).values_list("subject_id", flat=True))


@pytest.mark.integration
# transaction=True: migrations run real DDL, which cannot happen inside the
# per-test transaction the default django_db marker wraps around each test.
@pytest.mark.django_db(transaction=True)
class TestBackfillFirstAgentWrites:
    def test_marks_only_workspaces_where_an_agent_wrote(self) -> None:
        wrote_id, _, columns = new_board()
        agent = AgentFactory.create(workspace_id=wrote_id)
        create_task.execute(wrote_id, columns[0], TaskData(title="T"), actor=Actor.agent(agent.id))
        people_only_id, _, other_columns = new_board()
        AgentFactory.create(workspace_id=people_only_id)
        create_task.execute(people_only_id, other_columns[0], TaskData(title="T"), actor=a_person())
        _migrate(BEFORE)
        Milestone.objects.filter(kind=KIND).delete()

        _migrate(AFTER)

        assert _first_writes() == {wrote_id}

    def test_replay_keeps_one_milestone(self) -> None:
        workspace_id, _, columns = new_board()
        agent = AgentFactory.create(workspace_id=workspace_id)
        create_task.execute(
            workspace_id, columns[0], TaskData(title="T"), actor=Actor.agent(agent.id)
        )
        _migrate(BEFORE)
        Milestone.objects.filter(kind=KIND).delete()
        _migrate(AFTER)

        _migrate(BEFORE)
        _migrate(AFTER)

        assert Milestone.objects.filter(kind=KIND).count() == 1
