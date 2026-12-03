from dataclasses import dataclass
from enum import StrEnum

from apps.tasks.domain.exceptions import InvalidAgentStatus


class AgentStatus(StrEnum):
    """What an assigned agent reports about its work on one task.

    "waiting" is deliberately absent: "Waiting on you" comes from the task's
    open approval request (#22), not from a status an agent sets.
    """

    NONE = "none"
    WORKING = "working"
    STOPPED = "stopped"
    ERROR = "error"


def parse_agent_status(raw: str) -> AgentStatus:
    """Parse what an agent sent. Raises InvalidAgentStatus for anything else."""
    try:
        return AgentStatus(raw)
    except ValueError:
        allowed = ", ".join(status.value for status in AgentStatus)
        raise InvalidAgentStatus(f"Agent status must be one of: {allowed}.") from None


class ViaKind(StrEnum):
    PERSON = "person"
    TOKEN = "token"


@dataclass(frozen=True)
class StatusVia:
    """Whose connection an agent's current status came through (K240)."""

    kind: ViaKind
    name: str

    @property
    def label(self) -> str:
        """The line the board shows (K240.2): "via Ana Souza", "via token
        Claude desktop", or "via workspace token" for a token with no label."""
        if self.kind is ViaKind.PERSON:
            return f"via {self.name}"
        return f"via token {self.name}" if self.name else "via workspace token"


# WorkspaceToken.Kind's value for an OAuth connection (K107).
OAUTH_CONNECTION = "oauth"


def status_via(credential_kind: str, label: str, person_name: str | None) -> StatusVia | None:
    """What the board says about a workspace credential (approval #221,
    decision 3): an OAuth connection is the person who approved it, a static
    token its label (blank when it has none), since a pasted token may run
    on anyone's machine. A connection whose person was deleted names nobody."""
    if credential_kind != OAUTH_CONNECTION:
        return StatusVia(ViaKind.TOKEN, label)
    return None if person_name is None else StatusVia(ViaKind.PERSON, person_name)
