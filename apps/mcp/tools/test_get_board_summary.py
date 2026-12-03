from datetime import timedelta

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import get_board_summary
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks._stalled_helpers import quiet_for
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import (
    add_comment,
    assign_task,
    create_task,
    get_board_version,
    set_agent_status,
    set_task_dependencies,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestGetBoardSummary:
    def test_answers_the_board_in_a_few_lines(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board, name="Dev")
        columns = list_columns.execute(agent.workspace_id, board.id)
        working = create_task.execute(
            agent.workspace_id, columns[0].id, TaskData(title="Call"), actor=a_person()
        )
        assign_task.execute(agent.workspace_id, working.id, Actor.agent(agent.id), actor=a_person())
        set_agent_status.execute(Actor.agent(agent.id), working.id, AgentStatus.WORKING)
        last_agent_at = quiet_for(working.id, timedelta(hours=1))
        asked = create_task.execute(
            agent.workspace_id, columns[0].id, TaskData(title="Mail"), actor=a_person()
        )
        assign_task.execute(agent.workspace_id, asked.id, Actor.agent(agent.id), actor=a_person())
        add_comment.execute(agent.workspace_id, asked.id, "News?", actor=a_person())
        asked_at = quiet_for(asked.id, timedelta(hours=3))
        version = get_board_version.execute(agent.workspace_id, board.id)

        result = get_board_summary.TOOL.handler(agent, {"board_id": board.id})

        assert result == {
            "board": {"id": board.id, "name": "Sales"},
            "version": version.version,
            "cursor": version.cursor,
            "columns": [
                {"id": columns[0].id, "name": "To do", "count": 2},
                {"id": columns[1].id, "name": "Doing", "count": 0},
                {"id": columns[2].id, "name": "Done", "count": 0},
            ],
            "attention": [
                {
                    "id": working.id,
                    "key": working.key,
                    "title": "Call",
                    "column_id": columns[0].id,
                    "agents": [{"id": agent.id, "name": "Dev", "status": "working", "via": None}],
                    "stalled": True,
                    "waiting": False,
                }
            ],
            "attention_more": 0,
            "blocked": [],
            "blocked_more": 0,
            "last_agent_activity_at": last_agent_at.isoformat(),
            # K346: the agents ran 1 h ago, so the board is attended; the
            # card waiting for them is listed apart.
            "unattended": None,
            "waiting_for_agent": [
                {"id": asked.id, "key": asked.key, "since": asked_at.isoformat()}
            ],
            "waiting_for_agent_more": 0,
        }

    def test_names_each_blocked_card_and_what_blocks_it(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board, name="Dev")
        todo, doing, _ = list_columns.execute(agent.workspace_id, board.id)
        build = create_task.execute(
            agent.workspace_id, doing.id, TaskData(title="Build"), actor=a_person()
        )
        ship = create_task.execute(
            agent.workspace_id, todo.id, TaskData(title="Ship"), actor=a_person()
        )
        set_task_dependencies.execute(agent.workspace_id, ship.id, [build.id], actor=a_person())

        result = get_board_summary.TOOL.handler(agent, {"board_id": board.id})

        assert result["blocked"] == [
            {"id": ship.id, "key": ship.key, "column_id": todo.id, "blocked_by": [build.key]}
        ]
        assert result["blocked_more"] == 0

    def test_an_attended_board_has_no_unattended(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        task = create_task.execute(
            agent.workspace_id,
            list_columns.execute(agent.workspace_id, board.id)[0].id,
            TaskData(title="Call"),
            actor=a_person(),
        )
        assign_task.execute(agent.workspace_id, task.id, Actor.agent(agent.id), actor=a_person())
        add_comment.execute(agent.workspace_id, task.id, "On it", actor=Actor.agent(agent.id))

        assert get_board_summary.TOOL.handler(agent, {"board_id": board.id})["unattended"] is None

    def test_a_board_no_agent_wrote_on_for_7_hours_is_idle(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        agent = AgentFactory.create(board=board)
        task = create_task.execute(
            agent.workspace_id,
            list_columns.execute(agent.workspace_id, board.id)[0].id,
            TaskData(title="Call"),
            actor=a_person(),
        )
        add_comment.execute(agent.workspace_id, task.id, "On it", actor=Actor.agent(agent.id))
        since = quiet_for(task.id, timedelta(hours=7))

        result = get_board_summary.TOOL.handler(agent, {"board_id": board.id})

        # `task_ids` stays, always empty, for callers written before K346.
        assert result["unattended"] == {
            "reason": "idle",
            "since": since.isoformat(),
            "task_ids": [],
        }

    def test_a_board_of_another_workspace_is_a_tool_error(self) -> None:
        agent = AgentFactory.create()
        board = create_board.execute(agent.workspace_id, BoardData(name="Sales"))

        with pytest.raises(ToolError, match=rf"^Board {board.id} not found in this workspace\.$"):
            get_board_summary.TOOL.handler(
                FakeAgent(workspace_id=agent.workspace_id + 1), {"board_id": board.id}
            )

    def test_is_registered(self) -> None:
        assert TOOLS["get_board_summary"] is get_board_summary.TOOL


@pytest.mark.unit
class TestGetBoardSummarySchema:
    def test_board_id_is_required(self) -> None:
        with pytest.raises(InvalidArguments, match="'board_id' is required"):
            validate_arguments(get_board_summary.TOOL.input_schema, {})

    def test_takes_nothing_else(self) -> None:
        with pytest.raises(InvalidArguments):
            validate_arguments(get_board_summary.TOOL.input_schema, {"board_id": 1, "since": 1})
