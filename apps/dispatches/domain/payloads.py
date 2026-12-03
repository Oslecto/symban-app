"""The JSON body of a dispatch. Built once, when the dispatch is created, and
stored: every attempt sends the same bytes (CLAUDE.md, "Idempotency")."""

import json
from dataclasses import dataclass
from typing import Any

from apps.dispatches.domain.events import DispatchEvent, SubjectKind

# Any: JSON values are arbitrary (str, int, None, nested objects).
Payload = dict[str, Any]


@dataclass(frozen=True)
class AgentRef:
    id: int
    name: str


@dataclass(frozen=True)
class BoardRef:
    id: int
    name: str
    # K345: the board's page, absolute (apps/boards/domain/links.py).
    url: str


@dataclass(frozen=True)
class McpHint:
    tool: str
    arguments: Payload


@dataclass(frozen=True)
class TaskSnapshot:
    id: int
    title: str
    description: str
    column_id: int
    column_name: str
    # None for an archived task (#20): it keeps its column, not a place in it.
    position: int | None
    # K345: the card's page, absolute (apps/boards/domain/links.py).
    url: str


def _task_json(task: TaskSnapshot) -> Payload:
    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "column": {"id": task.column_id, "name": task.column_name},
        "position": task.position,
        "url": task.url,
    }


def _board_json(board: BoardRef) -> Payload:
    return {"id": board.id, "name": board.name, "url": board.url}


def build_payload(
    event: DispatchEvent,
    dispatch_id: str,
    created_at: str,
    agent: AgentRef,
    task: TaskSnapshot | None,
    board: BoardRef | None,
    hint: McpHint | None = None,
    activity: Payload | None = None,
) -> Payload:
    """`mcp` tells the agent what to call next: it reads the full task (and
    reports back) over MCP, never through a callback URL (ADR-001). It is
    `hint` when given (e.g. the answered approval request), else get_task.
    `activity` is the timeline entry that caused the dispatch (#9), as the
    MCP tools show it; None for a test dispatch."""
    if hint is None and task is not None:
        hint = McpHint(tool="get_task", arguments={"task_id": task.id})
    return {
        "event": event.value,
        "dispatch_id": dispatch_id,
        "created_at": created_at,
        "agent": {"id": agent.id, "name": agent.name},
        "board": None if board is None else _board_json(board),
        "task": None if task is None else _task_json(task),
        "activity": activity,
        "mcp": None if hint is None else {"tool": hint.tool, "arguments": hint.arguments},
    }


def encode(payload: Payload) -> bytes:
    """The exact bytes that are signed and sent."""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


# Workspace deliveries say which shape they carry; direct (version 1)
# payloads predate the field and keep their shape unchanged.
WORKSPACE_PAYLOAD_VERSION = 2


@dataclass(frozen=True)
class WorkspaceRef:
    id: int
    name: str


@dataclass(frozen=True)
class AssigneeRef:
    """A task assignee. `status` is the agent's status on the task; None
    for a person, who has none."""

    kind: str
    id: int
    name: str
    status: str | None


@dataclass(frozen=True)
class Subject:
    """What a change with no timeline entry is about, named as it is now."""

    kind: SubjectKind
    id: int
    name: str


@dataclass(frozen=True)
class Change:
    """A committed change with no timeline entry yet (#100): to a board, a
    column, an agent or a credential. It plays the part a task event's
    timeline entry plays: who did what. `details` say what changed and,
    for credentials, only whether one is set (never a URL, a secret, an
    Authorization value or a token). `actor` is None when the caller could
    not name one (see docs/webhooks.md); `credential` then names the
    workspace token that made it, when one did (K65)."""

    subject: Subject
    revision: int
    actor: Payload | None
    details: Payload
    credential: Payload | None = None


@dataclass(frozen=True)
class WorkspaceDispatch:
    """One event for a workspace webhook (K31.5). `recipient` is the
    workspace's manager agent; `target_agents` are the agents a direct
    delivery would have woken (actor excluded), empty when none.

    A task event has `task`, its `board` and `activity` (the timeline
    entry that caused it). A change with no timeline entry has `change`
    instead, `board` when it is about a board or a column, and no task."""

    event: DispatchEvent
    event_id: str
    dispatch_id: str
    created_at: str
    workspace: WorkspaceRef
    recipient: AgentRef
    task: TaskSnapshot | None
    board: BoardRef | None
    assignees: tuple[AssigneeRef, ...]
    target_agents: tuple[AgentRef, ...]
    activity: Payload | None
    hint: McpHint | None = None
    change: Change | None = None

    def __post_init__(self) -> None:
        if (self.activity is None) == (self.change is None):
            raise ValueError("A workspace dispatch has either an activity or a change.")


def _agent_json(agent: AgentRef) -> Payload:
    return {"id": agent.id, "name": agent.name}


def _change_json(change: Change) -> Payload:
    payload: Payload = {
        "subject": {
            "kind": change.subject.kind.value,
            "id": change.subject.id,
            "name": change.subject.name,
        },
        "revision": change.revision,
        "details": change.details,
    }
    # K65: only a change with no actor, made by a workspace token without
    # as_agent, names its credential; the key is absent otherwise.
    if change.credential is not None:
        payload["credential"] = change.credential
    return payload


def _default_hint(task: TaskSnapshot | None) -> McpHint | None:
    return None if task is None else McpHint(tool="get_task", arguments={"task_id": task.id})


def _actor(dispatch: WorkspaceDispatch) -> Payload | None:
    if dispatch.activity is not None:
        return dispatch.activity["actor"]
    assert dispatch.change is not None  # __post_init__: one of the two.
    return dispatch.change.actor


def build_workspace_payload(dispatch: WorkspaceDispatch) -> Payload:
    """Payload version 2, for a workspace webhook: everything a manager
    needs to route the event without a first round-trip. `actor` is the
    author of `activity` (or of `change`); `mcp` defaults to get_task for a
    task event, as in version 1, and is null for a change without a hint.
    `task`, `board`, `activity` and `change` are null when the event has
    none; the keys are always there. Secrets (webhook secrets, Authorization
    values, tokens) are never inputs, so they cannot end up in it."""
    hint = dispatch.hint or _default_hint(dispatch.task)
    board = dispatch.board
    return {
        "version": WORKSPACE_PAYLOAD_VERSION,
        "event": dispatch.event.value,
        "event_id": dispatch.event_id,
        "dispatch_id": dispatch.dispatch_id,
        "created_at": dispatch.created_at,
        "workspace": {"id": dispatch.workspace.id, "name": dispatch.workspace.name},
        "recipient": _agent_json(dispatch.recipient),
        "actor": _actor(dispatch),
        "board": None if board is None else _board_json(board),
        "task": None if dispatch.task is None else _task_json(dispatch.task),
        "assignees": [
            {"kind": a.kind, "id": a.id, "name": a.name, "status": a.status}
            for a in dispatch.assignees
        ],
        "target_agents": [_agent_json(agent) for agent in dispatch.target_agents],
        "activity": dispatch.activity,
        "change": None if dispatch.change is None else _change_json(dispatch.change),
        "mcp": None if hint is None else {"tool": hint.tool, "arguments": hint.arguments},
    }


def build_workspace_test_payload(
    event_id: str,
    dispatch_id: str,
    created_at: str,
    workspace: WorkspaceRef,
    recipient: AgentRef,
) -> Payload:
    """Version 2 body of a "Send test" to the workspace webhook (K31.6):
    the keys of every version 2 body, with nothing to route and no actor."""
    return {
        "version": WORKSPACE_PAYLOAD_VERSION,
        "event": DispatchEvent.TEST.value,
        "event_id": event_id,
        "dispatch_id": dispatch_id,
        "created_at": created_at,
        "workspace": {"id": workspace.id, "name": workspace.name},
        "recipient": _agent_json(recipient),
        "actor": None,
        "board": None,
        "task": None,
        "assignees": [],
        "target_agents": [],
        "activity": None,
        "change": None,
        "mcp": None,
    }


@dataclass(frozen=True)
class WorkspaceEvent:
    """What a use case publishes to its workspace webhook (K31.5.2). The
    payload adds what is read when it is queued: the task snapshot and
    assignees (`task_id`), or the board (`board_id`, for a board or column
    change). Exactly one of `activity` (a task event's timeline entry, as
    entry_json sends it) and `change` is set; WorkspaceDispatch checks it."""

    event: DispatchEvent
    event_id: str
    task_id: int | None = None
    board_id: int | None = None
    activity: Payload | None = None
    change: Change | None = None
    target_agent_ids: tuple[int, ...] = ()
    hint: McpHint | None = None
