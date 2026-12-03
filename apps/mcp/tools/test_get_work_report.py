from datetime import date

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns, set_board_visibility, update_board
from apps.mcp.agent import McpSession
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import get_work_report
from apps.mcp.tools.base import ToolError
from apps.tasks.domain.column_times import OldestCard, Stage, StageNow, StageStats
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task, move_task
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    WorkspaceFactory,
)


def _session(workspace_id: int, person_id: int | None) -> McpSession:
    return McpSession(AuthContext.for_oauth(workspace_id, 9, person_id=person_id))


def _workspace() -> tuple[int, int, int]:
    workspace_id = WorkspaceFactory.create().pk
    owner = MembershipFactory.create(
        workspace_id=workspace_id, role=Role.OWNER, user__first_name="Olga"
    ).user_id
    member = MembershipFactory.create(workspace_id=workspace_id, role=Role.MEMBER).user_id
    return workspace_id, owner, member


@pytest.mark.unit
def test_a_stage_with_numbers_as_the_contract_says() -> None:
    stage = Stage(
        12,
        "Review",
        StageStats(passages=6, median_seconds=39600, p90_seconds=187200, mean_seconds=68400),
        StageNow(5, 50400, OldestCard(1640, "K398", 276480), over_p90=True),
    )

    assert get_work_report.stage_json(stage) == {
        "column": {"id": 12, "name": "Review"},
        "passages": 6,
        "median_seconds": 39600,
        "p90_seconds": 187200,
        "mean_seconds": 68400,
        "now": {
            "count": 5,
            "median_age_seconds": 50400,
            "oldest": {"task_id": 1640, "key": "K398", "age_seconds": 276480},
            "over_p90": True,
        },
    }


@pytest.mark.integration
@pytest.mark.django_db
class TestGetWorkReport:
    def test_the_report_as_the_contract_says(self) -> None:
        workspace_id, owner, _ = _workspace()
        board = create_board.execute(
            workspace_id, BoardData(name="Plans", visibility=BoardVisibility.PRIVATE)
        )
        todo, doing, done = list_columns.execute(workspace_id, board.pk)
        by = Actor.person(owner)
        task = create_task.execute(workspace_id, todo.pk, TaskData(title="Ship"), actor=by)
        move_task.execute(workspace_id, task.pk, done.pk, actor=by)

        result = get_work_report.TOOL.handler(_session(workspace_id, owner), {})

        assert result["period"]["days"] == 7
        assert result["scope"] == "workspace"
        assert result["period"]["timezone"] == "America/Sao_Paulo"
        assert result["period"]["from"].endswith("T00:00:00-03:00")
        assert result["totals"] == {
            "delivered": 1,
            "created": 1,
            "worked": 1,
            "in_progress_now": 0,
            "in_progress_quiet": 0,
            "waiting_now": 0,
        }
        (row,) = result["boards"]
        flat = {"stages", "bottleneck_column_id"}
        assert {k: v for k, v in row.items() if not k.endswith("_by_day") and k not in flat} == {
            "id": board.pk,
            "name": "Plans",
            "private": True,
            "done_column": {"id": done.pk, "name": "Done"},
            "delivered": 1,
            "created": 1,
            "worked": 1,
            "in_progress_now": 0,
            "in_progress_quiet": 0,
            "waiting_now": 0,
        }
        # K407: the card's stay in To do lasted under a minute; it is in Done now.
        assert row["bottleneck_column_id"] is None
        assert row["stages"] == [
            {
                "column": {"id": todo.pk, "name": "To do"},
                "passages": 0,
                "median_seconds": None,
                "p90_seconds": None,
                "mean_seconds": None,
                "now": {"count": 0, "median_age_seconds": None, "oldest": None, "over_p90": False},
            },
            {
                "column": {"id": doing.pk, "name": "Doing"},
                "passages": 0,
                "median_seconds": None,
                "p90_seconds": None,
                "mean_seconds": None,
                "now": {"count": 0, "median_age_seconds": None, "oldest": None, "over_p90": False},
            },
            {
                "column": {"id": done.pk, "name": "Done"},
                "passages": None,
                "median_seconds": None,
                "p90_seconds": None,
                "mean_seconds": None,
                "now": {
                    "count": 1,
                    "median_age_seconds": row["stages"][2]["now"]["median_age_seconds"],
                    "oldest": {
                        "task_id": task.pk,
                        "key": task.key,
                        "age_seconds": row["stages"][2]["now"]["oldest"]["age_seconds"],
                    },
                    "over_p90": False,
                },
            },
        ]
        assert len(row["delivered_by_day"]) == 7
        assert row["delivered_by_day"][-1]["count"] == 1
        date.fromisoformat(row["worked_by_day"][0]["date"])
        (person,) = result["contributors"]
        assert {k: v for k, v in person.items() if not k.endswith("_by_day")} == {
            "kind": "person",
            "id": owner,
            "name": "Olga",
            "delivered": 1,
            "worked": 1,
            "boards": [{"id": board.pk, "name": "Plans", "delivered": 1, "worked": 1}],
        }

    def test_days_and_one_board(self) -> None:
        workspace_id, owner, _ = _workspace()
        create_board.execute(workspace_id, BoardData(name="Plans"))
        ops = create_board.execute(workspace_id, BoardData(name="Ops"))

        result = get_work_report.TOOL.handler(
            _session(workspace_id, owner), {"days": 30, "board_id": ops.pk}
        )

        assert result["period"]["days"] == 30
        assert [board["id"] for board in result["boards"]] == [ops.pk]

    def test_a_team_leader_gets_the_boards_they_open_and_everyone_on_their_teams(
        self,
    ) -> None:
        """K415: Growth (led) and the Workspace board; Olga's row counts
        Growth only, the boards' numbers are whole."""
        workspace_id, owner, leader = _workspace()
        growth = TeamFactory.create(workspace_id=workspace_id)
        TeamMemberFactory.create(team=growth, person_id=leader, is_leader=True)
        ours = create_board.execute(workspace_id, BoardData(name="Growth"))
        set_board_visibility.execute(
            workspace_id,
            ours.pk,
            BoardVisibility.TEAM,
            team_id=growth.pk,
            actor=Actor.person(owner),
        )
        open_board = create_board.execute(workspace_id, BoardData(name="Open"))
        by = Actor.person(owner)
        for board in (ours, open_board):
            todo, _, done = list_columns.execute(workspace_id, board.pk)
            task = create_task.execute(workspace_id, todo.pk, TaskData(title="Card"), actor=by)
            move_task.execute(workspace_id, task.pk, done.pk, actor=by)

        result = get_work_report.TOOL.handler(_session(workspace_id, leader), {})

        assert result["scope"] == "teams"
        assert [(b["name"], b["delivered"]) for b in result["boards"]] == [
            ("Growth", 1),
            ("Open", 1),
        ]
        assert [
            (c["id"], c["delivered"], [b["name"] for b in c["boards"]])
            for c in result["contributors"]
        ] == [(owner, 1, ["Growth"])]

    def test_a_member_gets_the_boards_they_open_and_only_their_own_row(self) -> None:
        workspace_id, owner, member = _workspace()
        create_board.execute(
            workspace_id, BoardData(name="Secret", visibility=BoardVisibility.PRIVATE)
        )
        plans = create_board.execute(workspace_id, BoardData(name="Plans"))
        todo, doing, done = list_columns.execute(workspace_id, plans.pk)
        for who, column in ((owner, done), (member, doing)):
            by = Actor.person(who)
            task = create_task.execute(workspace_id, todo.pk, TaskData(title="Card"), actor=by)
            move_task.execute(workspace_id, task.pk, column.pk, actor=by)

        result = get_work_report.TOOL.handler(_session(workspace_id, member), {})

        assert result["scope"] == "member"
        assert [(b["name"], b["delivered"], b["worked"]) for b in result["boards"]] == [
            ("Plans", 1, 2)
        ]
        assert [(c["id"], c["delivered"], c["worked"]) for c in result["contributors"]] == [
            (member, 0, 1)
        ]

    def test_a_person_gone_from_the_workspace_is_refused(self) -> None:
        workspace_id, _, _ = _workspace()
        gone = MembershipFactory.create().user_id

        with pytest.raises(ToolError, match=r"^Reports are for the workspace's people\.$"):
            get_work_report.TOOL.handler(_session(workspace_id, gone), {})

    def test_a_credential_with_no_person_is_refused(self) -> None:
        workspace_id, _, _ = _workspace()

        with pytest.raises(ToolError, match=r"^Reports are for the workspace's people"):
            get_work_report.TOOL.handler(_session(workspace_id, None), {})

    def test_an_agent_token_is_refused(self) -> None:
        workspace_id, _, _ = _workspace()
        board = create_board.execute(workspace_id, BoardData(name="Plans"))
        agent = AgentFactory.create(board_id=board.pk)
        session = McpSession(AuthContext.for_agent_token(workspace_id, 1, agent.pk), agent)

        with pytest.raises(ToolError, match=r"^Reports are for the workspace's people"):
            get_work_report.TOOL.handler(session, {})

    def test_an_archived_board_is_not_found(self) -> None:
        workspace_id, owner, _ = _workspace()
        create_board.execute(workspace_id, BoardData(name="Plans"))
        old = create_board.execute(workspace_id, BoardData(name="Old"))
        update_board.execute(workspace_id, old.pk, archived=True, actor=Actor.person(owner))

        with pytest.raises(ToolError, match=rf"^Board {old.pk} not found in this workspace\.$"):
            get_work_report.TOOL.handler(_session(workspace_id, owner), {"board_id": old.pk})

    @pytest.mark.parametrize("days", [0, 14, "7"])
    def test_the_schema_takes_7_30_or_90_days_only(self, days: object) -> None:
        with pytest.raises(InvalidArguments, match=r"^'days' must be"):
            validate_arguments(get_work_report.TOOL.input_schema, {"days": days})
