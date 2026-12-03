"""Test helper for the batch use cases (K177): a To do / Doing / Done board
with tasks in To do and an agent of that board to act as."""

from dataclasses import dataclass

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent, agent_event
from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import new_board
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import a_person


@dataclass(frozen=True)
class Batch:
    workspace_id: int
    board_id: int
    todo: int
    doing: int
    done: int
    agent: Actor
    tasks: dict[str, int]

    def ids(self, *titles: str) -> list[int]:
        return [self.tasks[title] for title in titles]

    def event(self, event_id: str = "batch-1") -> AgentEvent:
        return agent_event(self.agent.id, event_id)


def a_batch(*titles: str) -> Batch:
    workspace_id, board_id, (todo, doing, done) = new_board()
    agent = Actor.agent(AgentFactory.create(workspace_id=workspace_id).id)
    tasks = {
        title: create_task.execute(workspace_id, todo, TaskData(title=title), actor=a_person()).id
        for title in titles
    }
    return Batch(workspace_id, board_id, todo, doing, done, agent, tasks)
