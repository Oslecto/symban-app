import base64
import binascii

from apps.agents.domain.actors import Actor
from apps.agents.domain.entities import AgentColor
from apps.agents.domain.events import agent_event
from apps.agents.domain.images import check_image_size
from apps.agents.usecases import update_agent
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.agent_json import agent_errors, agent_json
from apps.mcp.tools.base import (
    EVENT_ID_PROPERTY,
    JSONObject,
    ToolError,
    WriteTool,
    with_as_agent,
)

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "agent_id": {
            "type": "integer",
            "minimum": 1,
            "description": "From list_agents.",
        },
        "name": {
            "type": "string",
            "description": "Unique on its board, ignoring case; at most 40 characters.",
        },
        # No enum on purpose (K109.1 review): a color outside the palette
        # gets the agents page's message from the use case, not a schema one.
        "color": {
            "type": "string",
            "description": "One of: " + ", ".join(color.value for color in AgentColor) + ".",
        },
        # K219.2: the agents page's Upload image and Remove.
        "image": {
            "type": "string",
            "description": 'Base64 PNG, JPEG or WebP, <=2 MB; "" removes it.',
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["agent_id", "event_id"],
    "additionalProperties": False,
}


def _image(arguments: JSONObject) -> bytes | None:
    """The `image` argument's bytes: None when left out, b"" ("") removes."""
    text = arguments.get("image")
    if text is None:
        return None
    # The base64 text is ~4/3 of the bytes: refuse an oversized one before
    # decoding it; the domain checks the exact size.
    check_image_size(len(text) * 3 // 4)
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ToolError("image is not valid base64.") from exc


def _update(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as the Edit form of the agents page (ADR-001).
    agent_id = arguments["agent_id"]
    with agent_errors(agent_id):
        image = _image(arguments)
        result = update_agent.execute(
            agent.workspace_id,
            agent_id,
            name=arguments.get("name"),
            color=arguments.get("color"),
            image=image,
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {"agent": agent_json(result.agent), "changed": list(result.changed)}


TOOL = WriteTool(
    name="update_agent",
    description=(
        "Edit an agent of your board (yourself included): name, color, image; omitted "
        "fields keep their value. changed lists what changed."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_update,
)
