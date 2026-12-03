"""The card_written event (K210): one write on a card by a person, an agent
or an integration. Pure: no Django, no I/O. The system's writes (a failed
delivery's status, a release) are not counted, so the actor is never None.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from apps.agents.domain.actors import Actor, ActorKind
from apps.analytics.domain.events import CARD_WRITTEN, AnalyticsEvent, PropertyValue


class CardAction(StrEnum):
    """The writes counted (K210 phase 1). The others (approvals,
    attachments, tags...) are K249."""

    CREATE = "create"
    MOVE = "move"
    UPDATE = "update"
    COMMENT = "comment"
    AGENT_STATUS = "agent_status"
    ASSIGN = "assign"


# Where each kind of actor can write from: a person only through the UI
# (MCP never acts as a person), an agent only through MCP. An integration
# is `email` or `integration` (webhook, form), by its preset.
_SOURCE = {ActorKind.PERSON: "web", ActorKind.AGENT: "mcp"}


@dataclass(frozen=True)
class CardWrite:
    """What the event says of one write. The names are read when the write
    happens (K261); `agent_name` is the writing agent's, blank for anyone
    else. `person_id` is the person an agent's or an integration's write
    counts under (an agent's: the person behind its credential, else the
    workspace's owner, K261; an integration's: the workspace's owner, K274),
    None when there is none; `email` is True for an integration of preset email;
    `first_agent_write` is the workspace's first write by an agent."""

    workspace_id: int
    board_id: int
    task_id: int
    action: CardAction
    actor: Actor
    workspace_name: str
    board_name: str
    agent_name: str = ""
    person_id: int | None = None
    email: bool = False
    first_agent_write: bool = False


def _source(write: CardWrite) -> str:
    if write.actor.is_integration:
        return "email" if write.email else "integration"
    return _SOURCE[write.actor.kind]


def _ids(write: CardWrite) -> tuple[int | None, str | None]:
    """user_id and device_id. A person counts under their id; an agent or
    an integration under write.person_id, so the funnel sign-up ->
    agent_connected -> card_written closes per user on the free plan, and
    an integration's cards are not an anonymous user's (K274). Without a
    person, the agent or the integration stands in as a device: never its
    id as user_id, which would collide with a person's."""
    if write.actor.kind is ActorKind.PERSON:
        return write.actor.id, None
    if write.person_id is not None:
        return write.person_id, None
    return None, f"{write.actor.kind.value}-{write.actor.id}"


def card_written_event(write: CardWrite, time: datetime) -> AnalyticsEvent:
    """Ids, kinds and the names of the workspace, the board and the agent:
    never a card's title, text, a person's name or an email."""
    properties: dict[str, PropertyValue] = {
        "board_id": write.board_id,
        "task_id": write.task_id,
        "action": write.action.value,
        "actor_kind": write.actor.kind.value,
        "source": _source(write),
        "is_first_agent_write_in_workspace": write.first_agent_write,
        "workspace_name": write.workspace_name,
        "board_name": write.board_name,
    }
    if write.actor.is_agent:
        properties["agent_id"] = write.actor.id
        properties["agent_name"] = write.agent_name
    user_id, device_id = _ids(write)
    return AnalyticsEvent(
        CARD_WRITTEN,
        time=time,
        user_id=user_id,
        device_id=device_id,
        workspace_id=write.workspace_id,
        properties=properties,
    )
