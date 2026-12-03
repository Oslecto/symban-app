"""Test helper: who a task's text can and cannot mention (K115)."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.utils import timezone

from apps.agents.factories import AgentFactory
from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory
from apps.boards.gateways import board_access_gateway
from apps.workspaces.factories import MembershipFactory, UserFactory
from core.rich_text import MentionRef

if TYPE_CHECKING:
    from apps.boards.models import Board

# Nobody has this id: the test database never gets that far.
MISSING_AGENT = MentionRef("agent", 2_000_000_000)


@dataclass(frozen=True)
class Cast:
    """A member and an active agent of the board, who can be mentioned,
    and everyone who cannot."""

    member: MentionRef
    agent: MentionRef
    other_board_agent: MentionRef
    other_workspace_agent: MentionRef
    archived_agent: MentionRef
    outsider: MentionRef
    no_access: MentionRef

    def invalid(self, name: str) -> MentionRef:
        """One of INVALID, by name."""
        return MISSING_AGENT if name == "missing_agent" else getattr(self, name)

    def member_json(self) -> dict[str, object]:
        return {"kind": "person", "id": self.member.id}

    def agent_json(self) -> dict[str, object]:
        return {"kind": "agent", "id": self.agent.id}


# Every way a mention can name someone who cannot be mentioned on the task.
INVALID = (
    "other_board_agent",
    "other_workspace_agent",
    "archived_agent",
    "outsider",
    "no_access",
    "missing_agent",
)


def token(ref: MentionRef, label: str = "Someone") -> str:
    return f"@[{label}]({ref.kind}:{ref.id})"


def cast(board: "Board") -> Cast:
    """Who a text on a task of `board` can and cannot mention. The board
    turns private (K412): its member opens it, and `no_access`, a person
    of the workspace who does not, cannot be mentioned."""
    workspace = board.workspace
    board_access_gateway.set_access(board.id, BoardVisibility.PRIVATE, None)
    member = MembershipFactory.create(workspace=workspace).user_id
    board_access_gateway.add_member(board.id, member)
    return Cast(
        member=MentionRef("person", member),
        agent=MentionRef("agent", AgentFactory.create(board=board).pk),
        other_board_agent=MentionRef(
            "agent", AgentFactory.create(board=BoardFactory.create(workspace=workspace)).pk
        ),
        other_workspace_agent=MentionRef(
            "agent", AgentFactory.create(board=BoardFactory.create()).pk
        ),
        archived_agent=MentionRef(
            "agent", AgentFactory.create(board=board, archived_at=timezone.now()).pk
        ),
        outsider=MentionRef("person", UserFactory.create().pk),
        no_access=MentionRef("person", MembershipFactory.create(workspace=workspace).user_id),
    )
