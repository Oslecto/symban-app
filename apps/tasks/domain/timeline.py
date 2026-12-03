"""A task's timeline as people and agents read it (#9, #19): the task
modal draws it and the MCP tools return it, from the same entries."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from apps.agents.domain.credentials import CredentialKind
from apps.boards.domain.card_fields import FieldType
from apps.tasks.domain.activity import ActivityKind, Payload
from apps.tasks.domain.checklists import item_label
from apps.tasks.domain.field_values import value_label
from apps.tasks.domain.mentions import mentioned_markdown, payload_mentions
from apps.tasks.domain.statuses import StatusVia
from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.people import first_name

SYSTEM_NAME = "Symban"


@dataclass(frozen=True)
class ActivityAuthor:
    """Who wrote an entry. `kind` is "person", "agent", "integration" (K134.2)
    or "system"; `id` is None for the system and for a deleted person, agent
    or integration. `color` is the agent's palette key, "" otherwise (people
    and integrations are neutral, as on the card).
    """

    kind: str
    id: int | None
    name: str
    initials: str
    color: str
    # K219.4: a person's or an agent's profile image, None for initials.
    image_id: UUID | None = None

    @property
    def is_agent(self) -> bool:
        return self.kind == "agent"


SYSTEM_AUTHOR = ActivityAuthor(kind="system", id=None, name=SYSTEM_NAME, initials="k", color="")


@dataclass(frozen=True)
class ActivityEntry:
    id: int
    kind: ActivityKind
    author: ActivityAuthor
    text: str
    payload: Payload
    created_at: datetime
    # K240.2: whose connection a status change came through, resolved from
    # status_credential_id by the use case that reads the timeline.
    via: StatusVia | None = None


# The credentials a person stands behind (K240): an agent token is the
# agent itself, so it names nobody else.
_VIA_CREDENTIALS = frozenset({CredentialKind.WORKSPACE_TOKEN, CredentialKind.OAUTH})


def status_credential_id(entry: ActivityEntry) -> int | None:
    """The workspace token or OAuth connection a status change came through
    (its payload's `credential`, K31), so the timeline can say whose
    connection it was (K240.2, approval #221 decision 4: status entries
    only). None for any other entry and for an agent token."""
    credential = entry.payload.get("credential")
    if entry.kind is not ActivityKind.STATUS_CHANGED or credential is None:
        return None
    return credential["id"] if credential["kind"] in _VIA_CREDENTIALS else None


def person_author(person: Person, image_id: UUID | None = None) -> ActivityAuthor:
    return ActivityAuthor(
        kind="person",
        id=person.id,
        name=person.display_name,
        initials=person.initials,
        color="",
        image_id=image_id,
    )


def agent_author(
    agent_id: int, name: str, color: str, image_id: UUID | None = None
) -> ActivityAuthor:
    # One letter, as the card's agent avatar (cards.agent_assignee).
    return ActivityAuthor(
        kind="agent",
        id=agent_id,
        name=name,
        initials=name[:1].upper(),
        color=color,
        image_id=image_id,
    )


def integration_author(integration_id: int, name: str) -> ActivityAuthor:
    # One letter like an agent, no color like a person: the timeline tells it
    # apart by its kind (an "Integration" tag), never as one of the agents.
    return ActivityAuthor(
        kind="integration", id=integration_id, name=name, initials=name[:1].upper(), color=""
    )


def deleted_author(kind: str) -> ActivityAuthor:
    """A person, agent or integration deleted since: the entry stays, its
    author is gone."""
    return ActivityAuthor(kind=kind, id=None, name=f"Deleted {kind}", initials="?", color="")


def entry_json(entry: ActivityEntry) -> Payload:
    """One entry as the MCP tools and the webhook payload send it."""
    author = entry.author
    return {
        "id": entry.id,
        "kind": entry.kind.value,
        "actor": {"kind": author.kind, "id": author.id, "name": author.name},
        "text": entry.text,
        "payload": entry.payload,
        "created_at": entry.created_at.isoformat(),
    }


@dataclass(frozen=True)
class TimelineItem:
    """One entry as the task modal draws it (#19). An event is one compact
    line (`line`); a bubble is dialogue: a comment, an approval request or
    its answer, showing the entry's text, with `line` saying what the
    author did ("asked for approval") and `quote` the question an answer
    answers, after `quote_lead` ("Code Agent asked:"). `message` is what an
    agent wrote with its own status change, shown under the event's line.
    `tag` marks a request's fate; `when` is relative to now. `mentioned`
    is the Markdown of the "Mentioned" chips of an entry that recorded
    mentions (K115), "" otherwise. `via` is whose connection a status
    change came through, "via Rita Moraes" (K240.2), "" otherwise.

    Text an author wrote (`entry.text` of a bubble, `quote`, `message`) is
    Markdown and rendered as such (K32.3); the rest is ours and stays plain.
    """

    entry: ActivityEntry
    bubble: bool
    line: str
    quote_lead: str
    quote: str
    tag: str
    message: str
    when: str
    mentioned: str
    via: str = ""
    # K269.2: an approval's chosen options, (key, label), in option order.
    choices: tuple[tuple[str, str], ...] = ()
    # K392: what a quote of this bubble names in its origin line, "In
    # [Ana Lima's comment](/t/<id>/#entry-N):", as Markdown link text; ""
    # for an event, which is not quoted.
    cite_as: str = ""


@dataclass(frozen=True)
class _Look:
    """What a renderer decides: a TimelineItem without its entry and time."""

    bubble: bool
    line: str
    quote_lead: str = ""
    quote: str = ""
    tag: str = ""
    message: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    # What a bubble is, for its quote's origin: "comment", "request", "answer".
    noun: str = ""


@dataclass(frozen=True)
class _Context:
    """What one entry's rendering needs to know about the others."""

    superseded: frozenset[int]
    answered: frozenset[int]
    withdrawn: frozenset[int]


def _is(author: ActivityAuthor, ref: Payload) -> bool:
    # An assignee names its kind; a status payload's `agent` is always one.
    return author.kind == ref.get("kind", "agent") and author.id == ref["id"]


def _event(line: str, message: str = "") -> _Look:
    return _Look(bubble=False, line=line, message=message)


def _created(entry: ActivityEntry, _: _Context) -> _Look:
    line = f"{entry.author.name} created this task in {entry.payload['column']['name']}"
    parent = entry.payload.get("parent")
    return _event(f"{line} as a subtask of “{parent['name']}”" if parent else line)


def _moved(entry: ActivityEntry, _: _Context) -> _Look:
    source, target = entry.payload["from_column"]["name"], entry.payload["to_column"]["name"]
    return _event(f"{entry.author.name} moved this from {source} to {target}")


def _parent_changed(author: str, payload: Payload) -> str:
    parent, previous = payload["parent"], payload["previous_parent"]
    if parent is None:
        return f"{author} took this out of “{previous['name']}”"
    if previous is None:
        return f"{author} made this a subtask of “{parent['name']}”"
    return f"{author} moved this from “{previous['name']}” to “{parent['name']}” as a subtask"


def _dependency_changed(author: str, payload: Payload) -> str:
    dependency = payload["dependency"]
    verb = "depend" if payload["added"] else "no longer depend"
    return f"{author} made this {verb} on {dependency['key']} “{dependency['name']}”"


# A card field's value shown as typed text, in quotes; a date or a number reads bare.
_QUOTED_FIELD_TYPES = {FieldType.TEXT, FieldType.URL, FieldType.SELECT}


def _card_field_changed(author: str, payload: Payload) -> str:
    field = payload["card_field"]
    type = FieldType(field["type"])
    if payload["cleared"]:
        return f"{author} cleared {field['name']}"
    if type is FieldType.LONG_TEXT:
        return f"{author} edited {field['name']}"
    label = value_label(type, payload["value"])
    return (
        f"{author} set {field['name']} to {f'“{label}”' if type in _QUOTED_FIELD_TYPES else label}"
    )


def _edited(entry: ActivityEntry, _: _Context) -> _Look:
    if entry.payload["fields"] == ["card_field"]:
        return _event(_card_field_changed(entry.author.name, entry.payload))
    if entry.payload["fields"] == ["parent"]:
        return _event(_parent_changed(entry.author.name, entry.payload))
    if entry.payload["fields"] == ["depends_on"]:
        return _event(_dependency_changed(entry.author.name, entry.payload))
    item = entry.payload.get("checklist_item")
    if item is not None:
        verb = "checked" if item["checked"] else "unchecked"
        return _event(f"{entry.author.name} {verb} “{item_label(item['text'])}” in the description")
    changes = []
    if "title" in entry.payload["fields"]:
        changes.append(f"renamed this to “{entry.payload['title']}”")
    if "description" in entry.payload["fields"]:
        changes.append("edited the description")
    return _event(f"{entry.author.name} {' and '.join(changes)}")


def _assigned(entry: ActivityEntry, _: _Context) -> _Look:
    assignee = entry.payload["assignee"]
    if _is(entry.author, assignee):
        return _event(f"{entry.author.name} took this task")
    return _event(f"{entry.author.name} assigned {assignee['name']}")


def _unassigned(entry: ActivityEntry, _: _Context) -> _Look:
    assignee = entry.payload["assignee"]
    if _is(entry.author, assignee):
        return _event(f"{entry.author.name} left this task")
    return _event(f"{entry.author.name} removed {assignee['name']}")


def _with_parent(line: str, payload: Payload) -> str:
    parent = payload.get("with_parent")
    return f"{line} with its parent “{parent['name']}”" if parent else line


def _archived(entry: ActivityEntry, _: _Context) -> _Look:
    return _event(_with_parent(f"{entry.author.name} archived this task", entry.payload))


def _unarchived(entry: ActivityEntry, _: _Context) -> _Look:
    line = f"{entry.author.name} restored this task to {entry.payload['column']['name']}"
    return _event(_with_parent(line, entry.payload))


def _attached(entry: ActivityEntry, _: _Context) -> _Look:
    return _event(f"{entry.author.name} attached {entry.payload['attachment']['name']}")


def _attachment_removed(entry: ActivityEntry, _: _Context) -> _Look:
    return _event(f"{entry.author.name} removed {entry.payload['attachment']['name']}")


def _status_changed(entry: ActivityEntry, _: _Context) -> _Look:
    agent, status = entry.payload["agent"], entry.payload["to"]
    if not _is(entry.author, agent):
        # Someone else's text about the agent (the system's webhook error):
        # ours, plain, part of the sentence.
        line = f"{entry.author.name} set {agent['name']} to {status}"
        return _event(f"{line}: {entry.text}" if entry.text else line)
    if status == "none":
        return _event(f"{agent['name']} cleared its status", entry.text)
    return _event(f"{agent['name']} is now {status}", entry.text)


def _comment(entry: ActivityEntry, _: _Context) -> _Look:
    return _Look(bubble=True, line="", noun="comment")


def _requested(entry: ActivityEntry, context: _Context) -> _Look:
    request_id = entry.payload["request_id"]
    # K413: the one person asked, by their name then; absent for anyone.
    to = entry.payload.get("to")
    if request_id in context.superseded:
        tag = "Superseded"
    elif request_id in context.withdrawn:
        tag = "Withdrawn"
    elif request_id in context.answered:
        tag = "Answered"
    else:
        tag = f"Waiting on {_first_name(to)}" if to else "Waiting on you"
    line = f"asked {to['name']}" if to else "asked for approval"
    return _Look(bubble=True, line=line, tag=tag, noun="request")


def _first_name(person: Payload) -> str:
    """K413: "Waiting on Ana", "approved for Ana"."""
    return first_name(str(person["name"]))


def _answered(verb: str) -> Callable[[ActivityEntry, _Context], _Look]:
    def render(entry: ActivityEntry, _: _Context) -> _Look:
        asker = entry.payload["agent"]["name"]
        # K269: an approval of a request with options names them; the
        # labels are the agent's text, shown plain.
        choices = tuple((c["key"], c["label"]) for c in entry.payload.get("choices", ()))
        line = "chose" if choices else verb
        # K413: someone else answered a request asked of one person.
        if "for" in entry.payload:
            line = f"{line} for {_first_name(entry.payload['for'])}"
        return _Look(
            bubble=True,
            line=line,
            quote_lead=f"{asker} asked:",
            quote=entry.payload["question"],
            choices=choices,
            noun="answer",
        )

    return render


def _withdrawn(entry: ActivityEntry, _: _Context) -> _Look:
    asker, question = entry.payload["agent"]["name"], entry.payload["question"]
    return _event(
        f"{entry.author.name} archived {asker}, which withdrew its approval request “{question}”"
    )


# One renderer per kind; test_timeline.py checks that none is missing.
RENDERERS: dict[ActivityKind, Callable[[ActivityEntry, _Context], _Look]] = {
    ActivityKind.CREATED: _created,
    ActivityKind.MOVED: _moved,
    ActivityKind.EDITED: _edited,
    ActivityKind.ASSIGNED: _assigned,
    ActivityKind.UNASSIGNED: _unassigned,
    ActivityKind.STATUS_CHANGED: _status_changed,
    ActivityKind.COMMENT: _comment,
    ActivityKind.APPROVAL_REQUESTED: _requested,
    ActivityKind.APPROVED: _answered("approved"),
    ActivityKind.REPLIED: _answered("replied"),
    ActivityKind.ARCHIVED: _archived,
    ActivityKind.UNARCHIVED: _unarchived,
    ActivityKind.ATTACHED: _attached,
    ActivityKind.ATTACHMENT_REMOVED: _attachment_removed,
    ActivityKind.APPROVAL_WITHDRAWN: _withdrawn,
}


def relative_time(then: datetime, now: datetime) -> str:
    """ "just now", "5 min ago", "3 h ago", "yesterday", "4 days ago", then
    the date ("Oct 2", with the year when it is not this one)."""
    seconds = (now - then).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    days = int(seconds // 86400)
    if days == 1:
        return "yesterday"
    if days < 7:
        return f"{days} days ago"
    date = f"{then:%b} {then.day}"
    return date if then.year == now.year else f"{date}, {then.year}"


def _context(entries: list[ActivityEntry]) -> _Context:
    superseded = {
        e.payload["superseded_request_id"]
        for e in entries
        if e.kind is ActivityKind.APPROVAL_REQUESTED and e.payload["superseded_request_id"]
    }
    answered = {
        e.payload["request_id"]
        for e in entries
        if e.kind in (ActivityKind.APPROVED, ActivityKind.REPLIED)
    }
    withdrawn = {
        e.payload["request_id"] for e in entries if e.kind is ActivityKind.APPROVAL_WITHDRAWN
    }
    return _Context(frozenset(superseded), frozenset(answered), frozenset(withdrawn))


def _cite_as(author: str, noun: str) -> str:
    """ "Ana Lima's comment" as Markdown link text: a "]" in the name would
    end the link early, so brackets and backslashes are escaped."""
    if not noun:
        return ""
    name = author.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    return f"{name}'s {noun}"


def timeline_items(entries: list[ActivityEntry], now: datetime) -> list[TimelineItem]:
    """The entries, in their order, as the modal draws them."""
    context = _context(entries)
    items = []
    for entry in entries:
        look = RENDERERS[entry.kind](entry, context)
        items.append(
            TimelineItem(
                entry=entry,
                bubble=look.bubble,
                line=look.line,
                quote_lead=look.quote_lead,
                quote=look.quote,
                tag=look.tag,
                message=look.message,
                when=relative_time(entry.created_at, now),
                mentioned=mentioned_markdown(payload_mentions(entry.payload)),
                via="" if entry.via is None else entry.via.label,
                choices=look.choices,
                cite_as=_cite_as(entry.author.name, look.noun),
            )
        )
    return items


def request_item(items: list[TimelineItem], request_id: int) -> TimelineItem | None:
    """The entry that asked approval request `request_id` (K392.2: the
    Waiting on you question quotes under it), or None when it is older than
    the timeline the modal reads."""
    asked = (
        item
        for item in items
        if item.entry.kind is ActivityKind.APPROVAL_REQUESTED
        and item.entry.payload["request_id"] == request_id
    )
    return next(asked, None)
