from datetime import timedelta

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks._stalled_helpers import newest_entry_at, quiet_for
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.stalled import TaskActivity
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import (
    archive_task,
    assign_task,
    create_task,
    list_task_activity,
    set_agent_status,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListTaskActivity:
    def test_each_task_with_its_last_activity_and_whether_it_is_stalled(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Dev"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        agent = Actor.agent(AgentFactory.create(board=board).id)
        idle, stuck, filed = (
            create_task.execute(workspace.id, todo.id, TaskData(title=t), actor=a_person()).id
            for t in ("Idle", "Stuck", "Filed")
        )
        for task_id in (stuck, filed):
            assign_task.execute(workspace.id, task_id, agent, actor=agent)
            set_agent_status.execute(agent, task_id, AgentStatus.WORKING)
        archive_task.execute(workspace.id, filed, actor=agent)
        quiet = {
            task_id: quiet_for(task_id, timedelta(hours=1)) for task_id in (idle, stuck, filed)
        }

        result = list_task_activity.execute(workspace.id, board.id)

        assert result == {
            idle: TaskActivity(last_activity_at=quiet[idle], stalled=False),
            stuck: TaskActivity(last_activity_at=quiet[stuck], stalled=True),
            filed: TaskActivity(last_activity_at=quiet[filed], stalled=True),
        }

    def test_a_recent_task_is_not_stalled(self) -> None:
        workspace = WorkspaceFactory.create()
        board = create_board.execute(workspace.id, BoardData(name="Dev"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        agent = Actor.agent(AgentFactory.create(board=board).id)
        task = create_task.execute(workspace.id, todo.id, TaskData(title="K62"), actor=agent)
        assign_task.execute(workspace.id, task.id, agent, actor=agent)
        set_agent_status.execute(agent, task.id, AgentStatus.WORKING)

        result = list_task_activity.execute(workspace.id, board.id)

        assert result == {task.id: TaskActivity(newest_entry_at(task.id), stalled=False)}

    def test_hides_another_workspace_board(self) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))

        with pytest.raises(BoardNotFound):
            list_task_activity.execute(WorkspaceFactory.create().id, theirs.id)
