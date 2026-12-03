from dataclasses import dataclass
from enum import StrEnum


class ActorKind(StrEnum):
    PERSON = "person"
    AGENT = "agent"
    INTEGRATION = "integration"


@dataclass(frozen=True)
class Actor:
    """Who does something: a person (Django user id), an agent (Agent id)
    or an integration (Integration id).

    The one type use cases take for "who acts" and "who is assigned", so the
    UI (a signed-in person) and MCP (an agent, from its token) share them.
    An integration only acts, from its inbound deliveries (ADR-002): it is
    never assigned, and no MCP token can act as one (MCP builds only
    person and agent actors).
    """

    kind: ActorKind
    id: int

    @classmethod
    def person(cls, user_id: int) -> "Actor":
        return cls(ActorKind.PERSON, user_id)

    @classmethod
    def agent(cls, agent_id: int) -> "Actor":
        return cls(ActorKind.AGENT, agent_id)

    @classmethod
    def integration(cls, integration_id: int) -> "Actor":
        return cls(ActorKind.INTEGRATION, integration_id)

    @property
    def is_integration(self) -> bool:
        return self.kind is ActorKind.INTEGRATION

    @property
    def is_agent(self) -> bool:
        return self.kind is ActorKind.AGENT
