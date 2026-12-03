from datetime import UTC, datetime

import pytest

from apps.tasks.domain.activity import ActivityKind, Payload
from apps.tasks.domain.announcements import _TEMPLATES, announcement, changed_task_ids, sentence
from apps.tasks.domain.changes import Change, ChangedTask
from apps.tasks.domain.timeline import SYSTEM_AUTHOR, ActivityAuthor, ActivityEntry, agent_author

CEO = agent_author(1, "Kanban CEO", "indigo")
RITA = ActivityAuthor(kind="person", id=2, name="Rita Moraes", initials="RM", color="")


def a_change(
    entry_id: int,
    kind: ActivityKind,
    *,
    author: ActivityAuthor = CEO,
    payload: Payload | None = None,
    key: str = "K38.5",
    title: str = "WebSocket signal for the board",
    task_id: int | None = None,
    archived: bool = False,
) -> Change:
    return Change(
        entry=ActivityEntry(
            id=entry_id,
            kind=kind,
            author=author,
            text="",
            payload=payload or {},
            created_at=datetime(2026, 11, 6, tzinfo=UTC),
        ),
        task=ChangedTask(
            id=entry_id if task_id is None else task_id,
            key=key,
            title=title,
            column_id=9,
            column_name="Now",
            archived=archived,
        ),
    )


def moved(entry_id: int = 1) -> Change:
    return a_change(
        entry_id, ActivityKind.MOVED, payload={"to_column": {"id": 5, "name": "Review"}}
    )


def commented(entry_id: int = 2) -> Change:
    return a_change(
        entry_id, ActivityKind.COMMENT, author=RITA, key="K54", title="Subtasks on cards"
    )


@pytest.mark.unit
class TestSentence:
    @pytest.mark.parametrize(
        ("kind", "payload", "expected"),
        [
            (
                ActivityKind.MOVED,
                {"to_column": {"id": 5, "name": "Review"}},
                "Kanban CEO moved K38.5 “WebSocket signal for the board” to Review.",
            ),
            (
                ActivityKind.CREATED,
                {"column": {"id": 4, "name": "Backlog"}},
                "Kanban CEO created K38.5 “WebSocket signal for the board” in Backlog.",
            ),
            (
                ActivityKind.COMMENT,
                {},
                "Kanban CEO commented on K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.EDITED,
                {"fields": ["title"]},
                "Kanban CEO edited K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.APPROVAL_REQUESTED,
                {"request_id": 3},
                "Kanban CEO asked you to approve K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.APPROVAL_REQUESTED,
                {"request_id": 3, "to": {"id": 7, "name": "Ana Souza"}},
                "Kanban CEO asked Ana Souza to approve K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.STATUS_CHANGED,
                {"agent": {"id": 1, "name": "Kanban CEO"}, "from": "none", "to": "working"},
                "Kanban CEO is now working on K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.STATUS_CHANGED,
                {"agent": {"id": 1, "name": "Kanban CEO"}, "from": "working", "to": "none"},
                "Kanban CEO cleared its status on K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.ARCHIVED,
                {"column": {"id": 9, "name": "Done"}},
                "Kanban CEO archived K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.UNARCHIVED,
                {"column": {"id": 9, "name": "Done"}},
                "Kanban CEO restored K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.ASSIGNED,
                {"assignee": {"kind": "agent", "id": 7, "name": "Dev"}},
                "Kanban CEO assigned Dev to K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.UNASSIGNED,
                {"assignee": {"kind": "agent", "id": 7, "name": "Dev"}},
                "Kanban CEO unassigned Dev from K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.APPROVED,
                {"request_id": 3},
                "Kanban CEO approved K38.5 “WebSocket signal for the board”.",
            ),
            (
                ActivityKind.REPLIED,
                {"request_id": 3},
                "Kanban CEO replied on K38.5 “WebSocket signal for the board”.",
            ),
        ],
    )
    def test_says_who_did_what_to_which_card(
        self, kind: ActivityKind, payload: Payload, expected: str
    ) -> None:
        assert sentence(a_change(1, kind, payload=payload)) == expected

    def test_a_status_names_the_agent_it_is_about_even_when_the_system_set_it(self) -> None:
        change = a_change(
            1,
            ActivityKind.STATUS_CHANGED,
            author=SYSTEM_AUTHOR,
            payload={"agent": {"id": 7, "name": "Dev"}, "from": "working", "to": "error"},
            key="K1",
            title="Ship",
        )

        assert sentence(change) == "Dev is now error on K1 “Ship”."

    def test_cuts_a_long_title_at_60_characters(self) -> None:
        title = "x" * 61

        said = sentence(a_change(1, ActivityKind.COMMENT, key="K1", title=title))

        assert said == f"Kanban CEO commented on K1 “{'x' * 60}…”."

    def test_keeps_a_title_of_exactly_60_characters(self) -> None:
        title = "x" * 60

        said = sentence(a_change(1, ActivityKind.COMMENT, key="K1", title=title))

        assert said == f"Kanban CEO commented on K1 “{title}”."

    def test_drops_the_key_a_title_written_before_k68_repeats(self) -> None:
        said = sentence(a_change(1, ActivityKind.COMMENT, key="K1", title="K1 — Ship"))

        assert said == "Kanban CEO commented on K1 “Ship”."


@pytest.mark.unit
class TestAnnouncement:
    def test_nothing_to_say_without_changes(self) -> None:
        assert announcement([], 0) == ""

    def test_one_change_is_said_in_full(self) -> None:
        assert announcement([moved()], 1) == (
            "Kanban CEO moved K38.5 “WebSocket signal for the board” to Review."
        )

    def test_two_changes_are_both_said_in_order(self) -> None:
        assert announcement([moved(), commented()], 2) == (
            "Kanban CEO moved K38.5 “WebSocket signal for the board” to Review. "
            "Rita Moraes commented on K54 “Subtasks on cards”."
        )

    def test_three_or_more_say_the_first_two_and_count_the_rest(self) -> None:
        changes = [moved(1), commented(2), moved(3), commented(4)]

        assert announcement(changes, 5) == (
            "Kanban CEO moved K38.5 “WebSocket signal for the board” to Review. "
            "Rita Moraes commented on K54 “Subtasks on cards”. "
            "And 3 more changes."
        )

    def test_one_more_change_is_singular(self) -> None:
        assert announcement([moved(1), commented(2), moved(3)], 3).endswith(" And 1 more change.")

    def test_approval_requests_come_first_then_the_order_they_happened(self) -> None:
        asked = a_change(
            9, ActivityKind.APPROVAL_REQUESTED, key="K7", title="Pricing", payload={"request_id": 1}
        )

        assert announcement([moved(1), commented(2), asked], 3) == (
            "Kanban CEO asked you to approve K7 “Pricing”. "
            "Kanban CEO moved K38.5 “WebSocket signal for the board” to Review. "
            "And 1 more change."
        )


@pytest.mark.unit
class TestChangedTaskIds:
    def test_cards_created_moved_or_edited_once_each_in_order(self) -> None:
        changes = [
            a_change(1, ActivityKind.MOVED, task_id=12),
            a_change(2, ActivityKind.CREATED, task_id=57),
            a_change(3, ActivityKind.EDITED, task_id=12),
            a_change(4, ActivityKind.EDITED, task_id=8),
        ]

        assert changed_task_ids(changes) == (12, 57, 8)

    @pytest.mark.parametrize(
        "kind",
        [
            ActivityKind.COMMENT,
            ActivityKind.ASSIGNED,
            ActivityKind.UNASSIGNED,
            ActivityKind.STATUS_CHANGED,
            ActivityKind.APPROVAL_REQUESTED,
            ActivityKind.APPROVED,
            ActivityKind.REPLIED,
            ActivityKind.ARCHIVED,
            ActivityKind.UNARCHIVED,
        ],
    )
    def test_other_changes_do_not_mark_the_card(self, kind: ActivityKind) -> None:
        assert changed_task_ids([a_change(1, kind, task_id=12)]) == ()

    def test_an_archived_card_is_not_marked(self) -> None:
        changes = [a_change(1, ActivityKind.MOVED, task_id=12, archived=True)]

        assert changed_task_ids(changes) == ()


@pytest.mark.unit
class TestEveryKindIsAnnounced:
    def test_every_kind_but_a_status_has_a_template(self) -> None:
        # STATUS_CHANGED has its own sentence (_status); every other kind needs one.
        missing = set(ActivityKind) - set(_TEMPLATES) - {ActivityKind.STATUS_CHANGED}

        assert not missing, f"BUG: _TEMPLATES has no sentence for {sorted(missing)}"

    @pytest.mark.parametrize(
        ("kind", "payload"),
        [
            (ActivityKind.ATTACHED, {"attachment": {"id": "a1", "name": "design.zip"}}),
            (
                ActivityKind.ATTACHMENT_REMOVED,
                {"attachment": {"id": "a1", "name": "design.zip"}},
            ),
            (
                ActivityKind.APPROVAL_WITHDRAWN,
                {"request_id": 3, "question": "Ship?", "agent": {"id": 7, "name": "Dev"}},
            ),
        ],
    )
    def test_the_live_region_says_the_change_instead_of_raising(
        self, kind: ActivityKind, payload: Payload
    ) -> None:
        try:
            said = sentence(a_change(1, kind, payload=payload))
        except KeyError as error:
            pytest.fail(f"BUG: sentence() raises KeyError for {kind.value}: {error}")

        assert "K38.5 \u201cWebSocket signal for the board\u201d" in said
