"""Test builders for K434: a task, an agent of its board and the credential
an MCP call to create_upload_link would come with."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.events import AgentEvent, agent_event
from apps.agents.factories import AgentFactory
from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.oauth.factories import oauth_connection
from apps.tasks.factories import TaskFactory
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 32


@dataclass(frozen=True)
class Place:
    task: "Task"
    actor: Actor
    auth: AuthContext
    person_id: int

    @property
    def workspace_id(self) -> int:
        return self.task.column.board.workspace_id

    def event(self, event_id: str = "evt-1") -> AgentEvent:
        return agent_event(self.actor.id, event_id)


def a_place(visibility: BoardVisibility = BoardVisibility.WORKSPACE) -> Place:
    """A task on a board, an agent of that board, and the OAuth connection of
    a member of the workspace (who opens the board unless it is private)."""
    workspace = WorkspaceFactory.create()
    board = BoardFactory.create(workspace=workspace, visibility=visibility)
    task = TaskFactory.create(column=ColumnFactory.create(board=board))
    agent = AgentFactory.create(workspace=workspace, board=board, name="Coder")
    person = MembershipFactory.create(workspace=workspace).user
    connection = oauth_connection(workspace.pk, person.pk)
    auth = AuthContext.for_oauth(workspace.pk, connection.pk, person_id=person.pk)
    return Place(task=task, actor=Actor.agent(agent.pk), auth=auth, person_id=person.pk)
