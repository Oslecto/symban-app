from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import McpSession
from apps.mcp.tools.base import JSONObject, SessionTool, ToolError
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.inbox import (
    DEFAULT_INBOX_LIMIT,
    MAX_INBOX_LIMIT,
    inbox_entry_json,
    inbox_item_json,
)
from apps.tasks.usecases import list_agents_inbox, list_my_inbox


def _agent_id(session: McpSession, arguments: JSONObject) -> int:
    """The agent whose inbox it is: `agent_id`, or an agent token's own
    agent. A workspace token names no agent, so it must say which."""
    if "agent_id" in arguments:
        agent_id: int = arguments["agent_id"]
        return agent_id
    if session.agent is None:
        raise ToolError(
            "agent_id is required with a workspace token (list_agents),"
            " or all_agents: true with board_id."
        )
    return session.agent.id


def _one_agent(session: McpSession, arguments: JSONObject) -> JSONObject:
    agent_id = _agent_id(session, arguments)
    with domain_errors_as_tool_errors((TaskError, BoardError)):
        page = list_my_inbox.execute(
            session.auth.workspace_id,
            agent_id,
            since=arguments.get("since"),
            limit=arguments.get("limit", DEFAULT_INBOX_LIMIT),
            board_id=arguments.get("board_id"),
        )
    return {
        "items": [inbox_item_json(item, agent_id) for item in page.items],
        "cursor": page.cursor,
        "has_more": page.has_more,
    }


def _every_agent(session: McpSession, arguments: JSONObject) -> JSONObject:
    """K350: a coordinator reads every agent of its board in one call, and
    only that board (the owner: never another board's items)."""
    if "agent_id" in arguments:
        raise ToolError("Give agent_id or all_agents, not both.")
    if "board_id" not in arguments:
        raise ToolError("board_id is required with all_agents (list_boards).")
    with domain_errors_as_tool_errors((BoardError,)):
        page = list_agents_inbox.execute(
            session.auth.workspace_id,
            arguments["board_id"],
            since=arguments.get("since"),
            limit=arguments.get("limit", DEFAULT_INBOX_LIMIT),
        )
    return {
        "items": [inbox_entry_json(entry) for entry in page.entries],
        "cursor": page.cursor,
        "has_more": page.has_more,
    }


def _list_my_inbox(session: McpSession, arguments: JSONObject) -> JSONObject:
    if arguments.get("all_agents"):
        return _every_agent(session, arguments)
    return _one_agent(session, arguments)


TOOL = SessionTool(
    name="list_my_inbox",
    description=(
        "An agent's inbox across boards: answers to its requests, comments on its tasks,"
        " mentions, its assignments. Oldest first, text cut to 280. No since: just the cursor. Dedupe by "
        "id."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "agent_id": {
                "type": "integer",
                "minimum": 1,
                "description": ("Whose inbox (your as_agent). Required with a workspace token."),
            },
            "all_agents": {
                "type": "boolean",
                "description": "Coordinator: every agent of board_id, with for_agents.",
            },
            "board_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Only this board. Required with all_agents.",
            },
            "since": {
                "type": "integer",
                "minimum": 0,
                "description": "The cursor of your previous call; 0 reads from the start.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_INBOX_LIMIT,
                "description": f"Items per call; {DEFAULT_INBOX_LIMIT} when left out.",
            },
        },
        "additionalProperties": False,
    },
    handler=_list_my_inbox,
)
