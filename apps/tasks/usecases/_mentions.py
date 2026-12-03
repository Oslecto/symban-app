"""Shared by the task use cases: mentions of people and agents (K115),
checked when a text is written and named when the timeline is read."""

from collections.abc import Iterable
from dataclasses import replace
from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor
from apps.agents.gateways import agent_gateway
from apps.agents.usecases import list_agents
from apps.boards.gateways import board_access_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.triggers import agents_to_trigger
from apps.dispatches.usecases import trigger_agents
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.exceptions import InvalidMention
from apps.tasks.domain.mentions import (
    Mentionable,
    MentionChip,
    MentionRef,
    mention_chips,
    mentions_of,
    named_mentions,
    new_mentions,
    payload_mentions,
)
from apps.tasks.domain.person_mentions import PersonMention, is_unseen
from apps.tasks.domain.timeline import ActivityEntry
from apps.tasks.usecases._timeline import activity_entry
from apps.workspaces.usecases import list_members
from core.rich_text import Mentions, markdown_to_plain

if TYPE_CHECKING:
    from apps.tasks.models import Activity


def written_mentions(actor: Actor, before: str, after: str) -> tuple[MentionRef, ...]:
    """The new mentions `actor` writes in `after`. An integration writes
    none (K115.2): its text comes from outside (ADR-002), so a token that
    looks like a mention stays plain text, is never checked (a bad one
    would lose the delivery) and is never recorded."""
    if actor.is_integration:
        return ()
    return new_mentions(before, after)


def _can_mention(workspace_id: int, board_id: int, ref: MentionRef) -> bool:
    """A person of the workspace who opens the task's board (K412), or an
    active agent of that board (an agent works only on its own board, K57)."""
    if ref.kind == "person":
        return ref.id in board_access_gateway.opener_ids(workspace_id, board_id)
    agent = agent_gateway.find_agent_in_workspace(workspace_id, ref.id)
    return agent is not None and agent.board_id == board_id and agent.archived_at is None


def check_new(workspace_id: int, board_id: int, refs: Iterable[MentionRef]) -> None:
    """Raises InvalidMention for the first of the new mentions that names
    someone who cannot be mentioned on a task of `board_id`. Call it before
    writing anything, inside the use case's transaction."""
    for ref in refs:
        if not _can_mention(workspace_id, board_id, ref):
            raise InvalidMention(ref)


def _agents(workspace_id: int) -> list[Mentionable]:
    # Archived ones too (K109): an old mention still names them.
    return [
        Mentionable(
            MentionRef("agent", agent.pk),
            agent.name,
            color=agent.color,
            archived=agent.archived_at is not None,
            image_id=agent.image_id,
        )
        for agent in list_agents.execute(workspace_id, include_archived=True, within=None)
    ]


def _people(workspace_id: int) -> list[Mentionable]:
    return [
        Mentionable(
            MentionRef("person", member.person.id),
            member.person.display_name,
            image_id=member.image_id,
        )
        for member in list_members.execute(workspace_id)
    ]


def chips(
    workspace_id: int, wanted: frozenset[MentionRef], reader: MentionRef | None
) -> dict[MentionRef, MentionChip]:
    """How each wanted mention shows now: the current name of the
    workspace's person or agent it names, or nothing for one it no longer
    names. Reads no table for a kind nobody wanted."""
    candidates = []
    if mentions_of(wanted, "agent"):
        candidates += _agents(workspace_id)
    if mentions_of(wanted, "person"):
        candidates += _people(workspace_id)
    return mention_chips(wanted, candidates, reader)


def named_entries(workspace_id: int, entries: list[ActivityEntry]) -> list[ActivityEntry]:
    """The entries with each recorded mention named as it is now, for
    agents, who read the payload rather than the chips."""
    wanted = frozenset(ref for entry in entries for ref in payload_mentions(entry.payload))
    if not wanted:
        return entries
    found = chips(workspace_id, wanted, reader=None)
    return [replace(entry, payload=named_mentions(entry.payload, found)) for entry in entries]


def wake_mentioned(
    actor: Actor, workspace_id: int, task_id: int, refs: Iterable[MentionRef], entry: ActivityEntry
) -> None:
    """Wake the agents among the new mentions `refs` with `task.mentioned`
    (K115.4), without assigning them; `entry` is the timeline entry that
    brought the mentions, sent with each mention named. A mention of a
    person, or only of the actor itself, sends nothing on either route.
    Call it inside the use case's transaction, with only the new mentions,
    so a replay (which has none) wakes nobody again."""
    agent_ids = [ref.id for ref in refs if ref.kind == "agent"]
    if not agents_to_trigger(actor, agent_ids):
        return
    [named] = named_entries(workspace_id, [entry])
    trigger_agents.execute(actor, DispatchEvent.TASK_MENTIONED, task_id, agent_ids, activity=named)


def mention_text(row: "Activity") -> str:
    """What brought a mention: the comment, or the task's description as
    it is now (an edit's entry keeps no text)."""
    return row.text if row.kind == ActivityKind.COMMENT else row.task.description


def person_mention(row: "Activity", names: Mentions, seen_until: int | None) -> PersonMention:
    """A timeline entry that mentions a person, as their Mentions panel
    (K115.5) and their open board's notifications (K232.2, K241) show it."""
    entry = activity_entry(row)
    return PersonMention(
        entry_id=entry.id,
        task_id=row.task.pk,
        task_key=row.task.key,
        task_title=row.task.title,
        author=entry.author,
        preview=markdown_to_plain(mention_text(row), names),
        created_at=entry.created_at,
        new=is_unseen(entry.id, seen_until),
    )
