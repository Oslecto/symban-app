from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from apps.tasks.domain.activity import ActivityKind, Payload
from apps.tasks.domain.statuses import StatusVia, ViaKind
from apps.tasks.domain.timeline import (
    SYSTEM_AUTHOR,
    ActivityAuthor,
    ActivityEntry,
    TimelineItem,
    agent_author,
    deleted_author,
    entry_json,
    integration_author,
    person_author,
    relative_time,
    request_item,
    status_credential_id,
    timeline_items,
)
from apps.workspaces.domain.people import build_person


@pytest.mark.unit
class TestAuthors:
    def test_a_person_and_an_agent_carry_their_image(self) -> None:
        # K219.4: the timeline avatar shows it instead of the initials.
        photo = UUID("00000000-0000-4000-8000-000000000002")

        person = person_author(build_person(4, "Ana", "Lima", "ana"), image_id=photo)
        agent = agent_author(9, "SDR Agent", "orange", image_id=photo)

        assert (person.image_id, person.is_agent) == (photo, False)
        assert (agent.image_id, agent.is_agent) == (photo, True)
        assert agent_author(9, "SDR Agent", "orange").image_id is None

    def test_a_person_by_display_name_with_initials(self) -> None:
        author = person_author(build_person(4, "Ana", "Lima", "ana"))

        assert author == ActivityAuthor(
            kind="person", id=4, name="Ana Lima", initials="AL", color=""
        )

    def test_an_agent_with_one_letter_and_its_color(self) -> None:
        assert agent_author(9, "SDR Agent", "orange") == ActivityAuthor(
            kind="agent", id=9, name="SDR Agent", initials="S", color="orange"
        )

    def test_an_integration_with_one_letter_and_no_color(self) -> None:
        # K134.2: neutral like a person, its own kind (the "Integration" tag).
        assert integration_author(3, "sentry") == ActivityAuthor(
            kind="integration", id=3, name="sentry", initials="S", color=""
        )

    def test_the_system(self) -> None:
        assert (SYSTEM_AUTHOR.kind, SYSTEM_AUTHOR.id, SYSTEM_AUTHOR.name) == (
            "system",
            None,
            "Symban",
        )

    @pytest.mark.parametrize(
        ("kind", "name"),
        [
            ("person", "Deleted person"),
            ("agent", "Deleted agent"),
            ("integration", "Deleted integration"),
        ],
    )
    def test_a_deleted_actor_keeps_its_kind(self, kind: str, name: str) -> None:
        assert deleted_author(kind) == ActivityAuthor(
            kind=kind, id=None, name=name, initials="?", color=""
        )


@pytest.mark.unit
def test_entry_json_is_the_shape_mcp_and_webhooks_send() -> None:
    entry = ActivityEntry(
        id=12,
        kind=ActivityKind.COMMENT,
        author=agent_author(9, "SDR Agent", "orange"),
        text="Draft sent",
        payload={},
        created_at=datetime(2026, 11, 4, 13, 0, tzinfo=UTC),
    )

    assert entry_json(entry) == {
        "id": 12,
        "kind": "comment",
        "actor": {"kind": "agent", "id": 9, "name": "SDR Agent"},
        "text": "Draft sent",
        "payload": {},
        "created_at": "2026-11-04T13:00:00+00:00",
    }


@pytest.mark.unit
def test_entry_json_names_an_integration_by_its_kind() -> None:
    entry = ActivityEntry(
        id=13,
        kind=ActivityKind.CREATED,
        author=integration_author(3, "Sentry"),
        text="",
        payload={"column": {"id": 1, "name": "To do"}},
        created_at=datetime(2026, 11, 4, 13, 0, tzinfo=UTC),
    )

    assert entry_json(entry)["actor"] == {"kind": "integration", "id": 3, "name": "Sentry"}


NOW = datetime(2026, 11, 4, 15, 0, tzinfo=UTC)
ANA = person_author(build_person(4, "Ana", "Lima", "ana"))
CODER = agent_author(9, "Code Agent", "orange")
CODER_REF = {"id": 9, "name": "Code Agent"}

# One plausible entry per kind, as the use cases write them.
SAMPLES: dict[ActivityKind, tuple[ActivityAuthor, str, Payload]] = {
    ActivityKind.CREATED: (ANA, "", {"column": {"id": 1, "name": "To do"}}),
    ActivityKind.MOVED: (
        ANA,
        "",
        {"from_column": {"id": 1, "name": "To do"}, "to_column": {"id": 3, "name": "Done"}},
    ),
    ActivityKind.EDITED: (ANA, "", {"fields": ["title"], "title": "Launch post"}),
    ActivityKind.ASSIGNED: (ANA, "", {"assignee": {"kind": "agent", **CODER_REF}}),
    ActivityKind.UNASSIGNED: (ANA, "", {"assignee": {"kind": "agent", **CODER_REF}}),
    ActivityKind.STATUS_CHANGED: (CODER, "", {"agent": CODER_REF, "from": "none", "to": "working"}),
    ActivityKind.COMMENT: (CODER, "Draft is up", {}),
    ActivityKind.APPROVAL_REQUESTED: (
        CODER,
        "Publish today?",
        {"request_id": 5, "action_label": "Publish", "superseded_request_id": None},
    ),
    ActivityKind.APPROVED: (
        ANA,
        "Go",
        {"request_id": 5, "question": "Publish today?", "agent": CODER_REF},
    ),
    ActivityKind.REPLIED: (
        ANA,
        "Wait",
        {"request_id": 5, "question": "Publish today?", "agent": CODER_REF},
    ),
    ActivityKind.ARCHIVED: (ANA, "", {"column": {"id": 3, "name": "Done"}}),
    ActivityKind.UNARCHIVED: (ANA, "", {"column": {"id": 3, "name": "Done"}}),
    ActivityKind.ATTACHED: (CODER, "", {"attachment": {"id": "a1b2", "name": "log.txt"}}),
    ActivityKind.ATTACHMENT_REMOVED: (ANA, "", {"attachment": {"id": "a1b2", "name": "log.txt"}}),
    ActivityKind.APPROVAL_WITHDRAWN: (
        ANA,
        "",
        {"request_id": 5, "question": "Publish today?", "agent": CODER_REF},
    ),
}


def _entry(
    kind: ActivityKind,
    author: ActivityAuthor = ANA,
    text: str = "",
    payload: Payload | None = None,
    entry_id: int = 1,
    at: datetime = NOW,
) -> ActivityEntry:
    return ActivityEntry(entry_id, kind, author, text, payload or {}, at)


def _item(kind: ActivityKind, author: ActivityAuthor, text: str, payload: Payload) -> TimelineItem:
    [item] = timeline_items([_entry(kind, author, text, payload)], NOW)
    return item


@pytest.mark.unit
class TestEveryKindHasARenderer:
    def test_the_samples_cover_every_kind(self) -> None:
        assert set(SAMPLES) == set(ActivityKind)

    @pytest.mark.parametrize("kind", list(ActivityKind))
    def test_renders_each_kind(self, kind: ActivityKind) -> None:
        item = _item(kind, *SAMPLES[kind])

        assert item.entry.kind is kind
        # A bubble shows the entry's text; an event line must say something.
        assert item.line or item.bubble


# K257.2: (card_field, the rest of the payload, the line) of a field value change.
CARD_FIELD_LINES: list[tuple[Payload, Payload, str]] = [
    (
        {"key": "deadline", "name": "Deadline", "type": "date"},
        {"value": "2026-11-28", "cleared": False},
        "Ana Lima set Deadline to Nov 28, 2026",
    ),
    (
        {"key": "estimate", "name": "Estimate", "type": "number"},
        {"value": "2.5", "cleared": False},
        "Ana Lima set Estimate to 2.5",
    ),
    (
        {"key": "risk", "name": "Risk", "type": "select"},
        {"value": "High", "cleared": False},
        "Ana Lima set Risk to “High”",
    ),
    (
        {"key": "notes", "name": "Notes", "type": "long_text"},
        {"cleared": False},
        "Ana Lima edited Notes",
    ),
    (
        {"key": "risk", "name": "Risk", "type": "select"},
        {"value": None, "cleared": True},
        "Ana Lima cleared Risk",
    ),
]


@pytest.mark.unit
class TestEventLines:
    @pytest.mark.parametrize(
        ("kind", "author", "payload", "line"),
        [
            (
                ActivityKind.CREATED,
                ANA,
                {"column": {"id": 1, "name": "To do"}},
                "Ana Lima created this task in To do",
            ),
            (
                ActivityKind.CREATED,
                ANA,
                {"column": {"id": 1, "name": "To do"}, "parent": {"id": 9, "name": "K54"}},
                "Ana Lima created this task in To do as a subtask of “K54”",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {"fields": ["parent"], "parent": {"id": 9, "name": "K54"}, "previous_parent": None},
                "Ana Lima made this a subtask of “K54”",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {
                    "fields": ["parent"],
                    "parent": {"id": 9, "name": "K55"},
                    "previous_parent": {"id": 8, "name": "K54"},
                },
                "Ana Lima moved this from “K54” to “K55” as a subtask",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {"fields": ["parent"], "parent": None, "previous_parent": {"id": 8, "name": "K54"}},
                "Ana Lima took this out of “K54”",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {
                    "fields": ["depends_on"],
                    "dependency": {"id": 9, "key": "K230", "name": "Ship"},
                    "added": True,
                },
                "Ana Lima made this depend on K230 “Ship”",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {
                    "fields": ["depends_on"],
                    "dependency": {"id": 9, "key": "K230", "name": "Ship"},
                    "added": False,
                },
                "Ana Lima made this no longer depend on K230 “Ship”",
            ),
            *[
                (
                    ActivityKind.EDITED,
                    ANA,
                    {"fields": ["card_field"], "card_field": field, **change},
                    line,
                )
                for field, change, line in CARD_FIELD_LINES
            ],
            (
                ActivityKind.MOVED,
                ANA,
                {"from_column": {"id": 1, "name": "To do"}, "to_column": {"id": 3, "name": "Done"}},
                "Ana Lima moved this from To do to Done",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {"fields": ["title"], "title": "Launch post"},
                "Ana Lima renamed this to “Launch post”",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {"fields": ["description"]},
                "Ana Lima edited the description",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {"fields": ["title", "description"], "title": "Post"},
                "Ana Lima renamed this to “Post” and edited the description",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {
                    "fields": ["description"],
                    "checklist_item": {"index": 1, "text": "Ship **v2**", "checked": True},
                },
                "Ana Lima checked “Ship v2” in the description",
            ),
            (
                ActivityKind.EDITED,
                ANA,
                {
                    "fields": ["description"],
                    "checklist_item": {"index": 0, "text": "x" * 90, "checked": False},
                },
                f"Ana Lima unchecked “{'x' * 79}…” in the description",
            ),
            (
                ActivityKind.ASSIGNED,
                ANA,
                {"assignee": {"kind": "agent", **CODER_REF}},
                "Ana Lima assigned Code Agent",
            ),
            (
                ActivityKind.ASSIGNED,
                CODER,
                {"assignee": {"kind": "agent", **CODER_REF}},
                "Code Agent took this task",
            ),
            (
                ActivityKind.UNASSIGNED,
                ANA,
                {"assignee": {"kind": "agent", **CODER_REF}},
                "Ana Lima removed Code Agent",
            ),
            (
                ActivityKind.UNASSIGNED,
                CODER,
                {"assignee": {"kind": "agent", **CODER_REF}},
                "Code Agent left this task",
            ),
            (
                ActivityKind.ARCHIVED,
                ANA,
                {"column": {"id": 3, "name": "Done"}},
                "Ana Lima archived this task",
            ),
            (
                ActivityKind.UNARCHIVED,
                CODER,
                {"column": {"id": 3, "name": "Done"}},
                "Code Agent restored this task to Done",
            ),
            (
                ActivityKind.ARCHIVED,
                ANA,
                {"column": {"id": 3, "name": "Done"}, "with_parent": {"id": 9, "name": "K54"}},
                "Ana Lima archived this task with its parent “K54”",
            ),
            (
                ActivityKind.UNARCHIVED,
                CODER,
                {"column": {"id": 3, "name": "Done"}, "with_parent": {"id": 9, "name": "K54"}},
                "Code Agent restored this task to Done with its parent “K54”",
            ),
            (
                ActivityKind.ATTACHED,
                CODER,
                {"attachment": {"id": "a1b2", "name": "log.txt"}},
                "Code Agent attached log.txt",
            ),
            (
                ActivityKind.ATTACHMENT_REMOVED,
                ANA,
                {"attachment": {"id": "a1b2", "name": "log.txt"}},
                "Ana Lima removed log.txt",
            ),
        ],
    )
    def test_says_what_happened_and_who_did_it(
        self, kind: ActivityKind, author: ActivityAuthor, payload: Payload, line: str
    ) -> None:
        item = _item(kind, author, "", payload)

        assert (item.bubble, item.line) == (False, line)

    def test_a_person_with_the_id_of_the_agent_is_not_the_agent(self) -> None:
        namesake = person_author(build_person(9, "Nine", "", "nine"))

        item = _item(
            ActivityKind.ASSIGNED, namesake, "", {"assignee": {"kind": "agent", **CODER_REF}}
        )

        assert item.line == "Nine assigned Code Agent"

    def test_an_agents_own_status_keeps_its_message_apart_from_the_sentence(self) -> None:
        # The message is the agent's own text (Markdown, K32.3); the sentence is ours.
        payload = {"agent": CODER_REF, "from": "working", "to": "stopped"}

        item = _item(ActivityKind.STATUS_CHANGED, CODER, "Need the **API key**", payload)

        assert (item.line, item.message) == ("Code Agent is now stopped", "Need the **API key**")

    def test_an_agents_own_status_without_a_message(self) -> None:
        payload = {"agent": CODER_REF, "from": "stopped", "to": "working"}

        item = _item(ActivityKind.STATUS_CHANGED, CODER, "", payload)

        assert (item.line, item.message) == ("Code Agent is now working", "")

    def test_the_system_putting_an_agent_in_error(self) -> None:
        payload = {"agent": CODER_REF, "from": "working", "to": "error"}

        item = _item(ActivityKind.STATUS_CHANGED, SYSTEM_AUTHOR, "HTTP 410", payload)

        # The webhook error is ours, not the agent's: it stays in the plain sentence.
        assert (item.line, item.message) == ("Symban set Code Agent to error: HTTP 410", "")

    def test_clearing_a_status(self) -> None:
        payload = {"agent": CODER_REF, "from": "working", "to": "none"}

        assert _item(ActivityKind.STATUS_CHANGED, CODER, "", payload).line == (
            "Code Agent cleared its status"
        )


STARTED = {"agent": CODER_REF, "from": "none", "to": "working"}


@pytest.mark.unit
class TestStatusVia:
    """K240.2 (approval #221, decision 4): a status entry says whose
    connection it came through; no other entry does."""

    @pytest.mark.parametrize("kind", ["oauth", "workspace_token"])
    def test_a_status_change_through_a_workspace_credential_names_it(self, kind: str) -> None:
        payload = {**STARTED, "source": "mcp", "credential": {"kind": kind, "id": 12}}

        assert status_credential_id(_entry(ActivityKind.STATUS_CHANGED, CODER, "", payload)) == 12

    @pytest.mark.parametrize(
        ("kind", "payload"),
        [
            # An agent token is the agent itself: nobody else to name.
            (
                ActivityKind.STATUS_CHANGED,
                {**STARTED, "credential": {"kind": "agent_token", "id": 3}},
            ),
            # A person, the system, or a change from before K31.
            (ActivityKind.STATUS_CHANGED, STARTED),
            (ActivityKind.COMMENT, {"credential": {"kind": "oauth", "id": 12}}),
        ],
    )
    def test_any_other_entry_names_no_credential(
        self, kind: ActivityKind, payload: Payload
    ) -> None:
        assert status_credential_id(_entry(kind, CODER, "", payload)) is None

    def test_the_line_says_whose_connection(self) -> None:
        entry = _entry(ActivityKind.STATUS_CHANGED, CODER, "", STARTED)
        rita = replace(entry, via=StatusVia(ViaKind.PERSON, "Rita Moraes"))

        [item, plain] = timeline_items([rita, entry], NOW)

        assert (item.line, item.via) == ("Code Agent is now working", "via Rita Moraes")
        assert plain.via == ""


@pytest.mark.unit
class TestDialogue:
    def test_a_comment_is_a_bubble_with_its_text(self) -> None:
        item = _item(ActivityKind.COMMENT, CODER, "Draft is up", {})

        assert (
            item.bubble,
            item.line,
            item.quote_lead,
            item.quote,
            item.tag,
            item.message,
            item.entry.text,
        ) == (True, "", "", "", "", "", "Draft is up")

    def test_an_open_request_is_waiting_on_you(self) -> None:
        item = _item(ActivityKind.APPROVAL_REQUESTED, *SAMPLES[ActivityKind.APPROVAL_REQUESTED])

        assert (item.bubble, item.line, item.tag) == (True, "asked for approval", "Waiting on you")

    def test_a_request_asked_of_one_person_names_them(self) -> None:
        # K413: "Dev asked Ana Souza", waiting on her while open.
        author, text, payload = SAMPLES[ActivityKind.APPROVAL_REQUESTED]
        to = {"id": 7, "name": "Ana Souza"}

        item = _item(ActivityKind.APPROVAL_REQUESTED, author, text, {**payload, "to": to})

        assert (item.line, item.tag) == ("asked Ana Souza", "Waiting on Ana")

    def test_a_request_answered_or_superseded_later_says_so(self) -> None:
        def ask(entry_id: int, request_id: int, superseded: int | None) -> ActivityEntry:
            payload = {
                "request_id": request_id,
                "action_label": "Approve",
                "superseded_request_id": superseded,
            }
            return _entry(ActivityKind.APPROVAL_REQUESTED, CODER, "Q", payload, entry_id)

        answer = _entry(
            ActivityKind.REPLIED,
            ANA,
            "Not yet",
            {"request_id": 6, "question": "Q", "agent": CODER_REF},
            entry_id=4,
        )

        items = timeline_items([ask(1, 5, None), ask(2, 6, 5), answer, ask(5, 7, None)], NOW)

        assert [item.tag for item in items] == ["Superseded", "Answered", "", "Waiting on you"]

    def test_a_withdrawn_request_says_so_and_names_who_archived_its_agent(self) -> None:
        ask = _entry(
            ActivityKind.APPROVAL_REQUESTED,
            CODER,
            "Publish today?",
            {"request_id": 5, "action_label": "Approve", "superseded_request_id": None},
        )
        withdrawn = _entry(
            ActivityKind.APPROVAL_WITHDRAWN, ANA, "", SAMPLES[ActivityKind.APPROVAL_WITHDRAWN][2], 2
        )

        items = timeline_items([ask, withdrawn], NOW)

        assert [item.tag for item in items] == ["Withdrawn", ""]
        assert (items[1].bubble, items[1].line) == (
            False,
            "Ana Lima archived Code Agent, which withdrew its approval request “Publish today?”",
        )

    @pytest.mark.parametrize(
        ("kind", "line"), [(ActivityKind.APPROVED, "approved"), (ActivityKind.REPLIED, "replied")]
    )
    def test_an_answer_quotes_the_question(self, kind: ActivityKind, line: str) -> None:
        item = _item(kind, *SAMPLES[kind])

        # Only the question is the agent's text; "<agent> asked:" is ours.
        assert (item.bubble, item.line, item.quote_lead, item.quote) == (
            True,
            line,
            "Code Agent asked:",
            "Publish today?",
        )

    @pytest.mark.parametrize("kind", [ActivityKind.APPROVED, ActivityKind.REPLIED])
    def test_an_answer_for_the_person_asked_says_for_whom(self, kind: ActivityKind) -> None:
        # K413: someone else answered a request asked of Ana.
        author, text, payload = SAMPLES[kind]

        item = _item(kind, author, text, {**payload, "for": {"id": 7, "name": "Ana Souza"}})

        assert item.line == f"{kind.value} for Ana"

    def test_a_choice_for_the_person_asked_says_for_whom(self) -> None:
        author, text, payload = SAMPLES[ActivityKind.APPROVED]
        extra = {"choices": [{"key": "A", "label": "Ship"}], "for": {"id": 7, "name": "Ana"}}

        item = _item(ActivityKind.APPROVED, author, text, {**payload, **extra})

        assert item.line == "chose for Ana"

    def test_an_answer_without_choices_lists_none(self) -> None:
        item = _item(ActivityKind.APPROVED, *SAMPLES[ActivityKind.APPROVED])

        assert (item.line, item.choices) == ("approved", ())

    def test_an_approval_with_choices_says_chose_and_lists_them(self) -> None:
        # K269.2: the options chosen, by key and label, in the payload's order.
        author, text, payload = SAMPLES[ActivityKind.APPROVED]
        chosen = [{"key": "A", "label": "Ship"}, {"key": "C", "label": "Drop"}]

        item = _item(ActivityKind.APPROVED, author, text, {**payload, "choices": chosen})

        assert (item.line, item.quote, item.choices) == (
            "chose",
            "Publish today?",
            (("A", "Ship"), ("C", "Drop")),
        )


@pytest.mark.unit
class TestRelativeTime:
    @pytest.mark.parametrize(
        ("then", "label"),
        [
            (datetime(2026, 11, 4, 14, 59, 31, tzinfo=UTC), "just now"),
            (datetime(2026, 11, 4, 14, 58, tzinfo=UTC), "2 min ago"),
            (datetime(2026, 11, 4, 12, 0, tzinfo=UTC), "3 h ago"),
            (datetime(2026, 11, 3, 9, 0, tzinfo=UTC), "yesterday"),
            (datetime(2026, 10, 30, 9, 0, tzinfo=UTC), "5 days ago"),
            (datetime(2026, 10, 2, 9, 0, tzinfo=UTC), "Oct 2"),
            (datetime(2025, 12, 24, 9, 0, tzinfo=UTC), "Dec 24, 2025"),
        ],
    )
    def test_reads_like_a_person_would_say_it(self, then: datetime, label: str) -> None:
        assert relative_time(then, NOW) == label

    def test_each_item_carries_its_relative_time(self) -> None:
        [item] = timeline_items(
            [_entry(ActivityKind.COMMENT, at=datetime(2026, 11, 4, 14, 0, tzinfo=UTC))], NOW
        )

        assert item.when == "1 h ago"


@pytest.mark.unit
class TestMentioned:
    def test_a_comment_lists_its_mentions_as_markdown_chips(self) -> None:
        payload = {"mentions": [{"kind": "agent", "id": 9}, {"kind": "person", "id": 4}]}

        item = _item(ActivityKind.COMMENT, ANA, "@[Code](agent:9) @[Ana](person:4)", payload)

        assert item.mentioned == "@[Deleted agent](agent:9) @[Former member](person:4)"

    def test_an_edit_lists_the_mentions_it_added(self) -> None:
        payload = {"fields": ["description"], "mentions_added": [{"kind": "agent", "id": 9}]}

        assert _item(ActivityKind.EDITED, ANA, "", payload).mentioned == (
            "@[Deleted agent](agent:9)"
        )

    def test_an_entry_without_mentions_has_no_line(self) -> None:
        assert _item(ActivityKind.COMMENT, CODER, "Draft is up", {}).mentioned == ""


@pytest.mark.unit
class TestCiteAs:
    """K392: what a quote of a bubble names in its origin line, "In
    [<cite_as>](/t/<id>/#entry-N):", as Markdown link text."""

    @pytest.mark.parametrize(
        ("kind", "cite_as"),
        [
            (ActivityKind.COMMENT, "Code Agent's comment"),
            (ActivityKind.APPROVAL_REQUESTED, "Code Agent's request"),
            (ActivityKind.APPROVED, "Ana Lima's answer"),
            (ActivityKind.REPLIED, "Ana Lima's answer"),
        ],
    )
    def test_a_bubble_names_its_author_and_what_it_is(
        self, kind: ActivityKind, cite_as: str
    ) -> None:
        author, text, payload = SAMPLES[kind]
        if kind is ActivityKind.COMMENT:
            author = CODER

        assert _item(kind, author, text, payload).cite_as == cite_as

    def test_an_event_is_not_quoted(self) -> None:
        assert _item(ActivityKind.MOVED, *SAMPLES[ActivityKind.MOVED]).cite_as == ""

    def test_brackets_and_backslashes_in_a_name_stay_text(self) -> None:
        # A "]" would end the link text early.
        author = agent_author(9, r"Bot [beta] \o/", "orange")

        item = _item(ActivityKind.COMMENT, author, "Hi", {})

        assert item.cite_as == r"Bot \[beta\] \\o/'s comment"


@pytest.mark.unit
class TestRequestItem:
    """K392.2: the Waiting on you question quotes under its request's entry."""

    def _ask(self, entry_id: int, request_id: int) -> ActivityEntry:
        payload = {"request_id": request_id, "action_label": "Go", "superseded_request_id": None}
        return _entry(ActivityKind.APPROVAL_REQUESTED, CODER, "Q", payload, entry_id)

    def test_is_the_entry_that_asked_it(self) -> None:
        comment = _entry(ActivityKind.COMMENT, CODER, "Hi", {}, 1)
        items = timeline_items([self._ask(2, 5), comment, self._ask(3, 6)], NOW)

        found = request_item(items, 6)

        assert found is not None
        assert (found.entry.id, found.cite_as) == (3, "Code Agent's request")

    def test_is_none_when_the_entry_is_not_in_the_timeline(self) -> None:
        # Older than the newest 200 entries the modal reads.
        assert request_item(timeline_items([self._ask(2, 5)], NOW), 9) is None
