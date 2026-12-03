from django.conf import settings

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, CredentialWriteTool, JSONObject, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.upload_links import curl_command
from apps.tasks.usecases import create_upload_link

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_id", "event_id"],
    "additionalProperties": False,
}


def _create_upload_link(
    agent: AuthenticatedAgent, auth: AuthContext, arguments: JSONObject
) -> JSONObject:
    # K434: the file goes to the link from the agent's shell, never through
    # the model; the upload view attaches it with add_attachment's rules.
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        link = create_upload_link.execute(
            auth,
            arguments["task_id"],
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    url = f"{settings.PUBLIC_BASE_URL}{link.path}"
    return {
        "upload_link": {
            "url": url,
            "expires_at": link.expires_at.isoformat(),
            "curl": curl_command(url),
        }
    }


TOOL = CredentialWriteTool(
    name="create_upload_link",
    description=(
        "A link to attach a file to a task, as you, outside the model: run the curl it "
        "returns. One use, 10 minutes; same rules as add_attachment."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_create_upload_link,
)
