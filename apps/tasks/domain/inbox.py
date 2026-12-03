"""An agent's inbox (K165): what concerns one agent, in one cheap call.

Instead of re-reading a board to learn that a person answered it, an agent
reads `list_my_inbox` with the cursor of its last call. The inbox is a
filter over the task timeline (domain/activity.py), across every board of
the workspace, of what others did that concerns the agent:

- an answer (approved or replied) to an approval request it asked;
- a comment on a task it is assigned to;
- the agent being assigned to a task;
- a mention of the agent (K115) in a comment, or added to a description
  when a task is created or edited. The agent's "seen" is its cursor.

It is the changes feed's sibling (domain/changes.py) and follows its
rules: the cursor is a timeline id, it only moves past entries older than
the settling window, and an entry can come twice (readers dedupe by id).
"""

from dataclasses import dataclass
from enum import StrEnum

from apps.tasks.domain.activity import ActivityKind, Payload
from apps.tasks.domain.changes import Change, clip_text
from apps.tasks.domain.mentions import payload_mentions
from apps.tasks.domain.timeline import ActivityEntry, entry_json
from core.rich_text import MentionRef

DEFAULT_INBOX_LIMIT = 50
MAX_INBOX_LIMIT = 200


class InboxKind(StrEnum):
    APPROVAL_ANSWERED = "approval_answered"
    COMMENT = "comment"
    ASSIGNED = "assigned"
    MENTION = "mention"


# The timeline kinds an inbox reads, and what each is called there.
INBOX_KINDS: dict[ActivityKind, InboxKind] = {
    ActivityKind.APPROVED: InboxKind.APPROVAL_ANSWERED,
    ActivityKind.REPLIED: InboxKind.APPROVAL_ANSWERED,
    ActivityKind.COMMENT: InboxKind.COMMENT,
    ActivityKind.ASSIGNED: InboxKind.ASSIGNED,
}


def inbox_kind(entry: ActivityEntry, agent_id: int) -> InboxKind:
    """What the entry is to the agent. A mention wins over what else it
    is: a comment on its task that also names it is one mention, not a
    comment (K115). A created or edited entry is read only for one."""
    if MentionRef("agent", agent_id) in payload_mentions(entry.payload):
        return InboxKind.MENTION
    return INBOX_KINDS[entry.kind]


@dataclass(frozen=True)
class InboxPage:
    """One page of an agent's inbox, oldest first. `cursor` is what to
    pass back as `since`; `has_more` says more items are already there."""

    items: tuple[Change, ...]
    cursor: int
    has_more: bool


def inbox_item_json(item: Change, agent_id: int) -> Payload:
    """One item as list_my_inbox sends it: short on purpose (an agent pays
    for every token on every poll), so no payload, no column and the text
    cut. An answer says which request it answers and how."""
    return {"id": item.entry.id, "kind": inbox_kind(item.entry, agent_id).value, **_body(item)}


def _body(item: Change) -> Payload:
    """What an item says besides its id and whom it is for."""
    entry = entry_json(item.entry)
    text, truncated = clip_text(item.entry.text)
    body: Payload = {
        "task": {"id": item.task.id, "key": item.task.key, "title": item.task.title},
        "actor": entry["actor"],
        "text": text,
        "text_truncated": truncated,
        "created_at": entry["created_at"],
    }
    if item.entry.kind in (ActivityKind.APPROVED, ActivityKind.REPLIED):
        body["request_id"] = item.entry.payload["request_id"]
        body["answer"] = item.entry.kind.value
        # K269: which options an approval chose, by key and label.
        if "choices" in item.entry.payload:
            body["choices"] = item.entry.payload["choices"]
    return body


# Every agent's inbox at once (K350): a coordinator reads one page and hands
# each item to the agent it concerns. An entry comes once, with each
# interested agent and what the entry is to it, because the same comment can
# mention one agent and be a comment on another's task.


@dataclass(frozen=True)
class AgentInterest:
    agent_id: int
    kind: InboxKind


@dataclass(frozen=True)
class InboxEntry:
    change: Change
    for_agents: tuple[AgentInterest, ...]


@dataclass(frozen=True)
class AgentsInboxPage:
    """One page of every agent's inbox, read as InboxPage. An entry that
    concerned only its author is left out, so a page can hold fewer than
    `limit` entries while `has_more` is true."""

    entries: tuple[InboxEntry, ...]
    cursor: int
    has_more: bool


def interested_agents(
    entry: ActivityEntry, assigned_agent_ids: frozenset[int], board_agent_ids: frozenset[int]
) -> tuple[AgentInterest, ...]:
    """The agents whose own inbox lists the entry, by id, each with the
    kind it has there: the mentioned ones, the asker of an answered
    request, the agents assigned to a commented task (`assigned_agent_ids`,
    read now) and an assigned agent. Never the author, and only agents of
    the board read (`board_agent_ids`): a coordinator never sees what
    concerns another board's agents (the owner, K350)."""
    agent_ids = {ref.id for ref in payload_mentions(entry.payload) if ref.kind == "agent"}
    if entry.kind in (ActivityKind.APPROVED, ActivityKind.REPLIED):
        agent_ids.add(entry.payload["agent"]["id"])
    elif entry.kind is ActivityKind.COMMENT:
        agent_ids |= assigned_agent_ids
    elif entry.kind is ActivityKind.ASSIGNED and entry.payload["assignee"]["kind"] == "agent":
        agent_ids.add(entry.payload["assignee"]["id"])
    agent_ids &= board_agent_ids
    if entry.author.kind == "agent":
        agent_ids.discard(entry.author.id)
    return tuple(AgentInterest(i, inbox_kind(entry, i)) for i in sorted(agent_ids))


def inbox_entry_json(entry: InboxEntry) -> Payload:
    """One entry of every agent's inbox: an inbox item whose `kind` is per
    agent, in `for_agents`."""
    for_agents = [{"agent_id": a.agent_id, "kind": a.kind.value} for a in entry.for_agents]
    return {"id": entry.change.entry.id, "for_agents": for_agents, **_body(entry.change)}
