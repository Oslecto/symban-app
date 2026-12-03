"""Mentions of people and agents in comments and descriptions (K115): which
ones a text has and how each shows to its reader now.

The mentions are the ones `core.rich_text.parse_mentions` finds, with the
very parser that renders the text, so a mention in code is never one.
core.rich_text is pure (no Django, no I/O); it is the one place that knows
the Markdown.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from uuid import UUID

from apps.agents.domain.images import avatar_path
from apps.tasks.domain.activity import Payload
from apps.tasks.domain.cards import CardAssignee
from core.rich_text import MentionChip, MentionKind, MentionRef, parse_mentions


@dataclass(frozen=True)
class Mentionable:
    """A person or an agent that a mention can name, as stored now."""

    ref: MentionRef
    name: str
    color: str = ""
    archived: bool = False
    # K219.4: the profile image, None for none.
    image_id: UUID | None = None


def mentioned(texts: Iterable[str]) -> frozenset[MentionRef]:
    """Every person and agent the texts mention."""
    return frozenset(ref for text in texts for ref in parse_mentions(text))


def mentions_of(refs: Iterable[MentionRef], kind: MentionKind) -> bool:
    return any(ref.kind == kind for ref in refs)


def mention_chips(
    wanted: frozenset[MentionRef], candidates: Iterable[Mentionable], reader: MentionRef | None
) -> dict[MentionRef, MentionChip]:
    """The chip of each wanted mention that names a candidate, marked when
    it names the reader. A mention of nobody left out shows as its label."""
    return {
        found.ref: MentionChip(
            found.name,
            color=found.color,
            archived=found.archived,
            me=found.ref == reader,
            image_url="" if found.image_id is None else avatar_path(found.image_id),
        )
        for found in candidates
        if found.ref in wanted
    }


# Where a timeline entry keeps its mentions (K115): a comment's are all of
# its text's; an edit's or a creation's are the description's new ones.
MENTION_KEYS = ("mentions", "mentions_added")
# What the timeline's "Mentioned" line reads for a ref that names nobody
# now: never the raw id.
_GONE = {"person": "Former member", "agent": "Deleted agent"}


def new_mentions(before: str, after: str) -> tuple[MentionRef, ...]:
    """The mentions `after` has that `before` did not, in the order they
    first appear: only these are checked and recorded, so an old mention
    of an agent archived since never blocks an edit."""
    old = set(parse_mentions(before))
    return tuple(ref for ref in parse_mentions(after) if ref not in old)


def mentions_json(refs: Iterable[MentionRef]) -> list[Payload]:
    """How a timeline payload keeps mentions: kind and id, no name."""
    return [{"kind": ref.kind, "id": ref.id} for ref in refs]


def payload_mentions(payload: Payload) -> tuple[MentionRef, ...]:
    """The mentions a timeline entry recorded."""
    return tuple(
        MentionRef(item["kind"], item["id"])
        for key in MENTION_KEYS
        for item in payload.get(key, ())
    )


def named_mentions(payload: Payload, chips: Mapping[MentionRef, MentionChip]) -> Payload:
    """The payload with each recorded mention named as it is now (None for
    one that names nobody now), for agents reading the timeline. A new
    dict: the stored payload is left alone."""
    if not any(key in payload for key in MENTION_KEYS):
        return payload
    named = dict(payload)
    for key in MENTION_KEYS:
        if key in payload:
            named[key] = [_named(item, chips) for item in payload[key]]
    return named


def _named(item: Payload, chips: Mapping[MentionRef, MentionChip]) -> Payload:
    chip = chips.get(MentionRef(item["kind"], item["id"]))
    return {**item, "name": None if chip is None else chip.name}


def mentioned_markdown(refs: Iterable[MentionRef]) -> str:
    """The timeline's "Mentioned" chips as Markdown, drawn by the same
    renderer as the text, so each shows with its current name."""
    return " ".join(f"@[{_GONE[ref.kind]}]({ref.kind}:{ref.id})" for ref in refs)


def autocomplete_json(candidates: Iterable[CardAssignee]) -> list[Payload]:
    """What the modal's @ autocomplete reads (K115.6, tasks/mentions.js):
    the ref its token writes, the name it shows and filters by, and the
    kind and agent color for its tag."""
    return [
        {"ref": c.key, "name": c.name, "kind": c.actor.kind.value, "color": c.color}
        for c in candidates
    ]
