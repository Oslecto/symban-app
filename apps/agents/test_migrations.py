from collections.abc import Iterator

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

HEX = [("agents", "0003_processedevent")]
KEY = [("agents", "0004_agent_color_palette_key")]

# The hex palette agents could pick before 0004, and the key each one lands
# on: the nearest --agent-* token by RGB distance. Five are exact matches.
OLD_HEX_TO_KEY = {
    "#4338ca": "indigo",
    "#7c3aed": "violet",
    "#be185d": "pink",
    "#0f766e": "green",
    "#0369a1": "blue",
    "#a21caf": "violet",
    "#1d4ed8": "indigo",
    "#475569": "slate",
}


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


def _create_agents(targets: list[tuple[str, str]], colors: list[str]) -> None:
    # The boards app is not an ancestor of these agents migrations; its
    # latest state is added to reach the Board model.
    # K68: the latest boards state has a key prefix, which the DB requires.
    state = [*targets, ("boards", "0010_board_key_prefix")]
    apps = _migrate(targets).loader.project_state(state).apps
    workspace = apps.get_model("workspaces", "Workspace").objects.create(name="Ana's")
    # With a board: back at the latest schema every agent has one (K57.1).
    apps.get_model("boards", "Board").objects.create(
        workspace=workspace, name="Board", key_prefix="B"
    )
    Agent = apps.get_model("agents", "Agent")
    for index, color in enumerate(colors):
        Agent.objects.create(workspace=workspace, name=f"Agent {index}", color=color)


def _colors(targets: list[tuple[str, str]]) -> list[str]:
    apps = _migrate(targets).loader.project_state(targets).apps
    agents = apps.get_model("agents", "Agent").objects.order_by("name")
    return [agent.color for agent in agents]


# transaction=True: migrations run real DDL, which cannot happen inside the
# per-test transaction the default django_db marker wraps around each test.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestAgentColorPaletteKey:
    def test_maps_every_old_hex_to_its_nearest_key(self) -> None:
        _create_agents(HEX, list(OLD_HEX_TO_KEY))

        assert _colors(KEY) == list(OLD_HEX_TO_KEY.values())

    def test_maps_an_off_palette_hex_and_ignores_case(self) -> None:
        # Rows written outside create_agent (admin, shell) may hold any hex.
        _create_agents(HEX, ["#FF7700", "#556b2f"])

        assert _colors(KEY) == ["orange", "olive"]

    def test_replay_after_a_rollback_keeps_the_keys(self) -> None:
        _create_agents(HEX, list(OLD_HEX_TO_KEY))
        _migrate(KEY)
        _migrate(HEX)

        assert _colors(KEY) == list(OLD_HEX_TO_KEY.values())

    def test_rollback_writes_a_hex_the_old_palette_accepts(self) -> None:
        _create_agents(KEY, ["orange", "olive", "green", "indigo"])

        assert _colors(HEX) == ["#be185d", "#475569", "#0f766e", "#4338ca"]
