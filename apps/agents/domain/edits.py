from dataclasses import dataclass
from uuid import UUID

from apps.agents.domain.entities import AgentColor
from apps.agents.domain.exceptions import EmptyAgentEdit
from apps.agents.domain.images import process_avatar
from apps.agents.domain.validators import normalize_agent_name, validate_agent_color


@dataclass(frozen=True)
class AgentEdit:
    """A validated edit of an agent (K109): the fields to set, None for a
    field left as it is. Build it with parse_agent_edit.

    `image` (K219) is the processed profile image to keep (process_avatar),
    b"" to remove the current one, or None to leave it."""

    name: str | None
    color: AgentColor | None
    image: bytes | None = None


def parse_agent_edit(name: str | None, color: str | None, image: bytes | None = None) -> AgentEdit:
    """Validate an edit with the same rules, and messages, as creating an
    agent; an image is processed (or refused) here, before anything is
    written. b"" removes the image. Raises EmptyAgentEdit when it names no
    field, InvalidAgentName, InvalidAgentColor or an ImageError."""
    if name is None and color is None and image is None:
        raise EmptyAgentEdit()
    return AgentEdit(
        name=None if name is None else normalize_agent_name(name),
        color=None if color is None else validate_agent_color(color),
        image=process_avatar(image) if image else image,
    )


def agent_changes(
    edit: AgentEdit,
    *,
    name: str,
    color: str,
    image_id: UUID | None = None,
    new_image_id: UUID | None = None,
) -> dict[str, dict[str, str]]:
    """What `edit` changes in an agent named `name` with `color` and the
    image `image_id`: each changed field with its old and new value, the
    details of `agent.updated`. An image is named by its id, "" for none;
    `new_image_id` is the id a new image is stored under. Empty when it
    changes nothing (mirror state: removing no image changes nothing)."""
    wanted = {
        "name": edit.name,
        "color": None if edit.color is None else edit.color.value,
        "image": None if edit.image is None else _image_value(new_image_id),
    }
    current = {"name": name, "color": color, "image": _image_value(image_id)}
    return {
        field: {"from": current[field], "to": value}
        for field, value in wanted.items()
        if value is not None and value != current[field]
    }


def _image_value(image_id: UUID | None) -> str:
    return "" if image_id is None else str(image_id)
