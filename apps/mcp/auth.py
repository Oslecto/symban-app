from apps.agents.usecases import authenticate_token, get_agent
from apps.analytics.usecases import record_agent_connected
from apps.mcp.agent import McpSession


def open_session(raw_token: str) -> McpSession:
    """The session a raw MCP token opens: its credential and, for an agent
    token, its agent.

    Raises InvalidToken for an unknown or revoked token, and AgentNotFound
    if the agent was deleted between the two reads. The `Agent` model
    satisfies AuthenticatedAgent, so tools get it as is. An agent token
    names its agent on every call: analytics records its connection (K209).
    """
    auth = authenticate_token.execute(raw_token)
    if auth.agent_id is None:
        return McpSession(auth)
    agent = get_agent.execute(auth.agent_id)
    record_agent_connected.execute(auth, agent.id)
    return McpSession(auth, agent)
