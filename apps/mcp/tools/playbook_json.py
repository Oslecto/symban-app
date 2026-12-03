"""How the playbook and role tools (K44) send versions and their history."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.exceptions import AgentError, AgentNotFound
from apps.agents.usecases import check_reach
from apps.boards.domain.exceptions import BoardError
from apps.mcp.tools.base import JSONObject, ToolError
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.playbooks.domain.entities import (
    ROLE_MAX_LENGTH,
    AgentRole,
    Document,
    Revision,
    RevisionSummary,
)
from apps.playbooks.domain.exceptions import PlaybookError
from apps.playbooks.usecases import get_playbook_board
from apps.tasks.domain.timeline import ActivityAuthor

if TYPE_CHECKING:
    from apps.boards.models import Board


def author_json(author: ActivityAuthor) -> JSONObject:
    """Who wrote a version, as list_activity names actors."""
    return {"kind": author.kind, "id": author.id, "name": author.name}


def revision_json(revision: Revision | None, max_length: int) -> JSONObject:
    """One version. None (no version yet) reads as version 0, empty."""
    if revision is None:
        return {
            "version": 0,
            "content": "",
            "max_length": max_length,
            "updated_at": None,
            "updated_by": None,
            "reverted_from_version": None,
        }
    return {
        "version": revision.version,
        "content": revision.content,
        "max_length": max_length,
        "updated_at": revision.created_at.isoformat(),
        "updated_by": author_json(revision.author),
        "reverted_from_version": revision.reverted_from_version,
    }


def summary_json(summary: RevisionSummary) -> JSONObject:
    """One history entry: no text, its size and lines changed."""
    return {
        "version": summary.version,
        "created_at": summary.created_at.isoformat(),
        "actor": author_json(summary.author),
        "reverted_from_version": summary.reverted_from_version,
        "length": summary.length,
        "lines_added": summary.changes.added,
        "lines_removed": summary.changes.removed,
    }


BASE_VERSION_PROPERTY: JSONObject = {
    "type": "integer",
    "minimum": 0,
    "description": "Version you read (0: none); stale saves nothing. Omit: last wins.",
}

UNKNOWN_AGENT = "agent_id {agent_id} is not an agent of your workspace (list_agents)."
AGENT_ID_PROPERTY: JSONObject = {
    "type": "integer",
    "minimum": 1,
    "description": "Whose role (list_agents).",
}


@contextmanager
def role_errors(agent_id: int) -> Iterator[None]:
    """The role tools' domain errors as ToolError. An unknown agent and one
    of another workspace read alike, as for as_agent (apps/mcp/acting.py)."""
    try:
        yield
    except AgentNotFound as exc:
        raise ToolError(UNKNOWN_AGENT.format(agent_id=agent_id)) from exc
    except (PlaybookError, AgentError) as exc:
        raise ToolError(str(exc)) from exc


def role_json(role: AgentRole) -> JSONObject:
    """An agent's role as get_agent_role returns it: get_playbook's shape
    plus the agent."""
    agent = {"id": role.agent_id, "name": role.agent_name}
    return {**revision_json(role.revision, ROLE_MAX_LENGTH), "agent": agent}


BOARD_ID_PROPERTY: JSONObject = {
    "type": "integer",
    "minimum": 1,
    "description": "Default: your agent token's board, else the first board.",
}


def playbook_board(auth: AuthContext, arguments: JSONObject) -> "Board | None":
    """The board a playbook tool works on (K57.2): `board_id`, else the
    board of an agent token's own agent, else the first board the
    credential reaches (K395.2). None while it reaches none."""
    with domain_errors_as_tool_errors((BoardError, AgentError)):
        return get_playbook_board.execute(
            auth.workspace_id,
            arguments.get("board_id"),
            agent_id=auth.agent_id,
            within=check_reach.board_ids(auth.viewer),
        )


# K438: the board's "Keep it running" instruction instead of its playbook, or
# (K438.2) the credential's person's own. No description, for the tools/list
# budget (request 627): the name and the enum say it; docs/mcp.md has the rest.
KEEP_RUNNING_PROPERTY: JSONObject = {"type": "string", "enum": ["board", "mine"]}
NO_PERSON = (
    'keep_running "mine" needs a person\'s credential (OAuth or a workspace token); '
    "an agent token has no person."
)


def keep_running_layer(auth: AuthContext, arguments: JSONObject) -> tuple[Document, int | None]:
    """Which of the board's texts a playbook tool works on, and whose: the
    playbook, the board's instruction, or the instruction of the person
    behind the credential, never a person named in the input (K438.2)."""
    layer = arguments.get("keep_running")
    if layer is None:
        return Document.PLAYBOOK, None
    if layer == "board":
        return Document.KEEP_RUNNING, None
    if auth.person_id is None:
        raise ToolError(NO_PERSON)
    return Document.KEEP_RUNNING, auth.person_id


def board_json(board: "Board | None") -> JSONObject | None:
    return None if board is None else {"id": board.id, "name": board.name}
