"""Builders for tag tests. A tag belongs to one board; the actor is an agent of it."""

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.models import Agent
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.models import Board
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Task


def task_with_agent() -> tuple[Task, Agent, Actor]:
    """A task and an agent of its board."""
    task = TaskFactory.create()
    agent = AgentFactory.create(board=task.board)
    return task, agent, Actor.agent(agent.id)


def task_on(board: Board) -> Task:
    """A task on `board`, which may already have columns."""
    column = board.columns.order_by("position").first()
    if column is None:
        column = ColumnFactory.create(board=board)
    return TaskFactory.create(column=column, board=board)


def another_board(workspace_id: int) -> Board:
    return BoardFactory.create(workspace_id=workspace_id)
