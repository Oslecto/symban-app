"""What a viewer reaches (K395.2): the boards it may read and write, and a
check per kind of id a tool takes. The viewer is an MCP credential's
(AuthContext.viewer) or, from K395.4, a page's signed-in person.

A workspace credential (a static workspace token or an OAuth connection)
reads with its person's access: the boards that person opens
(apps/boards/domain/access.py). With no person behind it (deleted), or a
person no longer in the workspace, only the workspace boards. An agent
token reads its own agent's board, whatever its visibility: the token is
the agent (K395, decision 8).

Every check raises the same domain error, with the same message, as the
lookup of an id that does not exist, so a caller cannot tell a board it
may not open from a missing one.
"""

from uuid import UUID

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.gateways import agent_gateway
from apps.boards.domain.access import Viewer
from apps.boards.domain.exceptions import BoardNotFound, ColumnNotFound
from apps.boards.gateways import board_access_gateway, column_gateway
from apps.integrations.domain.exceptions import IntegrationNotFound
from apps.integrations.gateways import integration_gateway
from apps.tasks.domain.exceptions import (
    ApprovalRequestNotFound,
    AttachmentNotFound,
    TagNotFound,
    TaskNotFound,
)
from apps.tasks.gateways import approval_gateway, attachment_gateway, tag_gateway, task_gateway


def board_ids(viewer: Viewer) -> set[int]:
    """Ids of the boards of the credential's workspace it reaches."""
    if viewer.agent_id is not None:
        return {_agent_board_id(viewer.workspace_id, viewer.agent_id)}
    return board_access_gateway.accessible_board_ids(viewer.workspace_id, viewer.person_id)


def _agent_board_id(workspace_id: int, agent_id: int) -> int:
    agent = agent_gateway.find_agent_in_workspace(workspace_id, agent_id)
    if agent is None:
        raise AgentNotFound()
    return agent.board_id


def _reaches(viewer: Viewer, board_id: int | None) -> bool:
    if board_id is None:
        return False
    if viewer.agent_id is not None:
        return _agent_board_id(viewer.workspace_id, viewer.agent_id) == board_id
    return board_access_gateway.can_access(viewer.workspace_id, board_id, viewer.person_id)


def board(viewer: Viewer, board_id: int) -> None:
    if not _reaches(viewer, board_id):
        raise BoardNotFound.in_workspace(board_id)


def column(viewer: Viewer, column_id: int) -> None:
    found = column_gateway.find_column(viewer.workspace_id, column_id)
    if not _reaches(viewer, None if found is None else found.board_id):
        raise ColumnNotFound()


def task(viewer: Viewer, task_id: int) -> None:
    if not _reaches(viewer, task_gateway.find_board_id(viewer.workspace_id, task_id)):
        raise TaskNotFound()


def agent(viewer: Viewer, agent_id: int) -> None:
    found = agent_gateway.find_agent_in_workspace(viewer.workspace_id, agent_id)
    if not _reaches(viewer, None if found is None else found.board_id):
        raise AgentNotFound()


def integration(viewer: Viewer, integration_id: int) -> None:
    try:
        board_id = integration_gateway.get_integration(viewer.workspace_id, integration_id).board_id
    except IntegrationNotFound:
        board_id = None
    if not _reaches(viewer, board_id):
        raise IntegrationNotFound(integration_id)


def approval_request(viewer: Viewer, request_id: int) -> None:
    found = approval_gateway.find_request(viewer.workspace_id, request_id)
    task_id = None if found is None else found.task_id
    board_id = None if task_id is None else task_gateway.find_board_id(viewer.workspace_id, task_id)
    if not _reaches(viewer, board_id):
        raise ApprovalRequestNotFound()


def attachment(viewer: Viewer, attachment_id: UUID) -> None:
    found = attachment_gateway.find(viewer.workspace_id, attachment_id)
    task_id = None if found is None else found.task_id
    board_id = None if task_id is None else task_gateway.find_board_id(viewer.workspace_id, task_id)
    if not _reaches(viewer, board_id):
        raise AttachmentNotFound()


def tag(viewer: Viewer, tag_id: int) -> None:
    if not _reaches(viewer, tag_gateway.find_board_id(viewer.workspace_id, tag_id)):
        raise TagNotFound()
