from collections.abc import Collection
from typing import TYPE_CHECKING

from apps.agents.gateways import agent_gateway
from apps.boards.gateways import board_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.agents.models import Agent


@user_action("list_agents")
def execute(
    workspace_id: int,
    board_id: int | None = None,
    *,
    include_archived: bool = False,
    within: "Collection[int] | None",
) -> list["Agent"]:
    """The agents of one workspace, by name, each with its board; only
    those of `board_id` when given (K57.3). Archived agents (K109) only
    with `include_archived`. Read-only, so it takes no actor.

    Shared by the onboarding's live list (K189.2) and the MCP
    `list_agents` tool (#10). Only the agents of the boards `within` when
    given (K395.2: the boards an MCP credential reaches). Raises
    BoardNotFound for a board of another workspace. `within` has no
    default (K395.4): a caller always says which boards it may show, None
    only for every board of the workspace.
    """
    if board_id is not None:
        board_gateway.get_board(workspace_id, board_id)
    return agent_gateway.list_agents(
        workspace_id, board_id, include_archived=include_archived, within=within
    )
