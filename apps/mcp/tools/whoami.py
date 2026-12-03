from typing import TYPE_CHECKING

from apps.analytics.usecases import record_agent_connected
from apps.mcp.agent import AuthenticatedAgent, McpSession
from apps.mcp.tools.base import JSONObject, SessionTool
from apps.mcp.tools.playbook_json import board_json, role_errors
from apps.playbooks.usecases import get_agent_role, get_playbook, get_playbook_board

if TYPE_CHECKING:
    from apps.boards.models import Board


def _agent_json(agent: AuthenticatedAgent) -> JSONObject:
    return {
        "id": agent.id,
        "name": agent.name,
        "workspace_id": agent.workspace_id,
        "color": agent.color,
    }


def _playbook_json(workspace_id: int, board: "Board | None") -> JSONObject:
    # Only the version: an agent re-reads get_playbook when it changes,
    # instead of carrying up to 20,000 characters on every whoami (K44).
    # Of the board get_playbook reads with the same arguments (K57.2).
    playbook = None if board is None else get_playbook.execute(workspace_id, board_id=board.id)
    return {
        "board_id": None if board is None else board.id,
        "version": 0 if playbook is None else playbook.version,
        "updated_at": None if playbook is None else playbook.created_at.isoformat(),
    }


def _acting_as(session: McpSession, agent_id: int | None) -> JSONObject | None:
    """The agent `agent_id` (the id you send as as_agent) with its role, or
    an agent token's own agent when no id is given; None for a workspace
    token without one. The role comes whole: it is what the agent is.

    A given agent_id is the first call the playbook asks an agent to make:
    analytics records the agent's connection there (K209), unless it is
    archived (it cannot act, as as_agent refuses it)."""
    if agent_id is None:
        if session.agent is None:
            return None
        agent_id = session.agent.id
    workspace_id = session.auth.workspace_id
    with role_errors(agent_id):
        role = get_agent_role.execute(workspace_id, agent_id)
        board = get_playbook_board.execute(workspace_id, agent_id=agent_id, within=None)
    if not role.agent_archived:
        record_agent_connected.execute(session.auth, agent_id)
    revision = role.revision
    return {
        "id": role.agent_id,
        "name": role.agent_name,
        "color": role.agent_color,
        "archived": role.agent_archived,
        "role": {
            "version": 0 if revision is None else revision.version,
            "content": "" if revision is None else revision.content,
        },
        # The board the agent belongs to and its playbook (K57.2): what this
        # agent follows, even when the token's default board is another.
        "board": board_json(board),
        "playbook": _playbook_json(workspace_id, board),
    }


def _whoami(session: McpSession, arguments: JSONObject) -> JSONObject:
    # The agent keys stay, null for a workspace token, so a client reading
    # `id` sees "no agent" rather than a missing key.
    auth = session.auth
    if session.agent is None:
        identity = {"id": None, "name": None, "workspace_id": auth.workspace_id, "color": None}
    else:
        identity = _agent_json(session.agent)
    credential = {"kind": auth.credential_kind.value, "id": auth.credential_id, "scope": auth.scope}
    return {
        **identity,
        "credential": credential,
        "playbook": _playbook_json(
            auth.workspace_id,
            get_playbook_board.execute(auth.workspace_id, agent_id=auth.agent_id, within=None),
        ),
        "acting_as": _acting_as(session, arguments.get("agent_id")),
    }


TOOL = SessionTool(
    name="whoami",
    description=(
        "Your workspace, credential and an agent token's own agent. playbook: its version; "
        "re-read it when it changes. agent_id adds acting_as: that agent's role and board."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "agent_id": {
                "type": "integer",
                "minimum": 1,
                "description": "The agent you act as (your as_agent id), for its role.",
            }
        },
        "additionalProperties": False,
    },
    handler=_whoami,
)
