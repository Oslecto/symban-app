"""A board where an agent has work in every state, for the archive tests
(K109): open, done and archived tasks it is assigned to, and an open
approval request it asked, next to one another agent asked."""

from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.tasks.factories import TaskAssigneeFactory, TaskFactory
from apps.tasks.usecases import request_approval
from apps.workspaces.factories import a_person


class World:
    def __init__(self) -> None:
        self.board = BoardFactory.create()
        self.workspace_id = self.board.workspace_id
        todo = ColumnFactory.create(board=self.board, name="To do", position=0)
        done = ColumnFactory.create(board=self.board, name="Done", position=1)
        self.coder = AgentFactory.create(board=self.board, name="Coder")
        self.ceo = AgentFactory.create(board=self.board, name="CEO")
        self.person = a_person()
        self.open_task = TaskFactory.create(column=todo)
        self.done_task = TaskFactory.create(column=done)
        self.archived_task = TaskFactory.create(
            column=todo, archived_at=timezone.now(), position=None
        )
        self.asked_task = TaskFactory.create(column=todo)
        self.ceo_task = TaskFactory.create(column=todo)
        for task in (self.open_task, self.done_task, self.archived_task, self.asked_task):
            TaskAssigneeFactory.create(task=task, agent=self.coder)
        self.request = request_approval.execute(
            Actor.agent(self.coder.pk), self.workspace_id, self.asked_task.pk, "Ship?", None, "q1"
        )
        self.ceo_request = request_approval.execute(
            Actor.agent(self.ceo.pk), self.workspace_id, self.ceo_task.pk, "Plan?", None, "q2"
        )
