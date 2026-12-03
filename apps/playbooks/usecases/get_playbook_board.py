from collections.abc import Collection
from typing import TYPE_CHECKING

from apps.agents.gateways import agent_gateway
from apps.playbooks.usecases import _documents
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.boards.models import Board


@user_action("get_playbook")
def execute(
    workspace_id: int,
    board_id: int | None = None,
    *,
    agent_id: int | None = None,
    within: "Collection[int] | None",
) -> "Board | None":
    """Which board's playbook a caller means (K57.2): `board_id` when
    given; else the board of `agent_id` (the agent an agent token belongs
    to, so an agent reads its own board's rules); else the workspace's
    oldest board (of the boards `within`, when given: K395.2, the boards
    an MCP credential reaches). None while the workspace has no board.
    `within` has no default (K395.4): a caller always says which boards it
    may show, None only for every board of the workspace.

    The playbook tools and whoami name this board in their answer; the
    playbook page (/playbook/) opens it. Read-only.

    Raises BoardNotFound for a board of another workspace, or AgentNotFound
    for an agent of another workspace.
    """
    if board_id is None and agent_id is not None:
        board_id = agent_gateway.get_agent(workspace_id, agent_id).board_id
    return _documents.playbook_board(workspace_id, board_id, within)
