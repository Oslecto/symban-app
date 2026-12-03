from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class AgentColor(StrEnum):
    """The colors an agent can pick, as keys of the design palette.

    The UI paints `var(--agent-<key>)` from core/static/css/tokens.css, so the
    hex lives in one place; core/test_tokens.py pins a token with AA contrast
    behind white initials for every key. Status colors (ok green, wait amber,
    err red) have no key, so an agent never reads as a status.
    """

    ORANGE = "orange"
    BLUE = "blue"
    VIOLET = "violet"
    GREEN = "green"
    INDIGO = "indigo"
    OLIVE = "olive"
    PINK = "pink"
    SLATE = "slate"


@dataclass(frozen=True)
class AgentData:
    """Intent to create an agent, as typed by the user. Not yet validated."""

    name: str
    color: str


@dataclass(frozen=True)
class AgentCard:
    """An agent as the agents page lists it. `token_prefix` is the start of
    its working MCP token (enough to recognize it, never enough to use it),
    or None when it has none; `token_last_used_at` is when that token last
    reached /mcp, or None (no token, or never used). `webhook_url` is "" when dispatches have
    nowhere to go; `webhook_secret_prefix` is the start of the signing
    secret, or None before one is issued. `has_webhook_authorization` says
    whether an Authorization value is saved: the value itself is write-only.
    `board_id`/`board_name` are the board it belongs to (K57.3): the page's
    tab, and "Name · Board" in workspace-wide lists."""

    id: int
    name: str
    color: str
    token_prefix: str | None
    token_last_used_at: datetime | None
    webhook_url: str
    webhook_secret_prefix: str | None
    has_webhook_authorization: bool
    board_id: int
    board_name: str
    # K109.3: when it was archived (None while active), and what archiving
    # it would release: its open tasks and its open approval requests.
    archived_at: datetime | None = None
    open_task_count: int = 0
    open_request_count: int = 0
    # K219: its profile image (served at /avatars/<id>.webp), None without.
    image_id: UUID | None = None
