from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


@dataclass(frozen=True)
class Person:
    """A human actor in a workspace, as the UI and MCP show it.

    `id` is the Django user id: the same person is the same id in every
    workspace view, assignment and timeline entry.
    """

    id: int
    display_name: str
    initials: str
    color: str


class Role(StrEnum):
    """A person's role in their workspace (K141). Workspace-wide: see
    roles.py for what each one may do."""

    OWNER = "owner"
    MEMBER = "member"

    @property
    def label(self) -> str:
        return self.value.capitalize()

    @property
    def with_article(self) -> str:
        """ "an owner" / "a member", for sentences such as "Ana is now an owner"."""
        return f"an {self.value}" if self is Role.OWNER else f"a {self.value}"


@dataclass(frozen=True)
class Member:
    """A person of the workspace with what the Members page shows."""

    person: Person
    email: str
    role: Role
    joined_at: datetime
    # K219.3: their photo in this workspace, None for initials.
    image_id: UUID | None = None


@dataclass(frozen=True)
class DemoSeed:
    """What seed_demo left in the database: who signs in, the board to open
    and the agent with its fresh MCP token (`token` is the raw value, shown
    once, like on the agents page)."""

    email: str
    board_id: int
    agent_name: str
    token: str
