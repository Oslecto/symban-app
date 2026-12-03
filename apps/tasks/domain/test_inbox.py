from datetime import UTC, datetime

import pytest

from apps.tasks.domain.activity import ActivityKind, Payload
from apps.tasks.domain.changes import MAX_CHANGE_TEXT, Change, ChangedTask
from apps.tasks.domain.inbox import (
    INBOX_KINDS,
    AgentInterest,
    InboxEntry,
    InboxKind,
    inbox_entry_json,
    inbox_item_json,
    inbox_kind,
    interested_agents,
)
from apps.tasks.domain.timeline import ActivityEntry, agent_author, person_author
from apps.workspaces.domain.people import build_person

AT = datetime(2026, 11, 12, 8, 0, tzinfo=UTC)
# The agent whose inbox it is.
ME = 2
TASK = ChangedTask(
    id=411, key="K165", title="Inbox", column_id=2, column_name="Doing", archived=False
)


def item(kind: ActivityKind, text: str = "", payload: Payload | None = None) -> Change:
    author = person_author(build_person(7, "Ana", "Lima", "ana"))
    entry = ActivityEntry(
        id=90, kind=kind, author=author, text=text, payload=payload or {}, created_at=AT
    )
    return Change(entry=entry, task=TASK)


def common(kind: str, text: str, truncated: bool = False) -> Payload:
    return {
        "id": 90,
        "kind": kind,
        "task": {"id": 411, "key": "K165", "title": "Inbox"},
        "actor": {"kind": "person", "id": 7, "name": "Ana Lima"},
        "text": text,
        "text_truncated": truncated,
        "created_at": AT.isoformat(),
    }


@pytest.mark.unit
class TestInboxItemJson:
    @pytest.mark.parametrize("kind", [ActivityKind.APPROVED, ActivityKind.REPLIED])
    def test_an_answer_names_its_request_and_how_it_was_answered(self, kind: ActivityKind) -> None:
        answer = item(kind, "Go with A", {"request_id": 146, "question": "Q?", "agent": {}})

        assert inbox_item_json(answer, ME) == {
            **common("approval_answered", "Go with A"),
            "request_id": 146,
            "answer": kind.value,
        }

    def test_an_approval_with_options_names_the_choices(self) -> None:
        chosen = [{"key": "B", "label": "Wait"}]
        answer = item(ActivityKind.APPROVED, "", {"request_id": 146, "choices": chosen})

        assert inbox_item_json(answer, ME) == {
            **common("approval_answered", ""),
            "request_id": 146,
            "answer": "approved",
            "choices": chosen,
        }

    def test_a_comment_has_no_payload_and_its_text_cut(self) -> None:
        long = "x" * (MAX_CHANGE_TEXT + 1)

        assert inbox_item_json(item(ActivityKind.COMMENT, long), ME) == common(
            "comment", "x" * MAX_CHANGE_TEXT, truncated=True
        )

    def test_an_assignment_drops_its_payload(self) -> None:
        payload = {"assignee": {"kind": "agent", "id": 2, "name": "Dev"}}

        assert inbox_item_json(item(ActivityKind.ASSIGNED, payload=payload), ME) == common(
            "assigned", ""
        )


@pytest.mark.unit
class TestInboxKinds:
    def test_reads_answers_comments_and_assignments_only(self) -> None:
        assert INBOX_KINDS == {
            ActivityKind.APPROVED: InboxKind.APPROVAL_ANSWERED,
            ActivityKind.REPLIED: InboxKind.APPROVAL_ANSWERED,
            ActivityKind.COMMENT: InboxKind.COMMENT,
            ActivityKind.ASSIGNED: InboxKind.ASSIGNED,
        }


def mentions(*refs: tuple[str, int]) -> list[Payload]:
    return [{"kind": kind, "id": id} for kind, id in refs]


@pytest.mark.unit
class TestInboxKind:
    def test_a_comment_mentioning_the_agent_is_a_mention_not_a_comment(self) -> None:
        entry = item(ActivityKind.COMMENT, payload={"mentions": mentions(("agent", ME))}).entry

        assert inbox_kind(entry, ME) == InboxKind.MENTION

    @pytest.mark.parametrize("kind", [ActivityKind.CREATED, ActivityKind.EDITED])
    def test_a_description_that_added_a_mention_of_the_agent_is_a_mention(
        self, kind: ActivityKind
    ) -> None:
        payload = {"mentions_added": mentions(("person", 7), ("agent", ME))}

        assert inbox_kind(item(kind, payload=payload).entry, ME) == InboxKind.MENTION

    def test_a_comment_mentioning_someone_else_stays_a_comment(self) -> None:
        payload = {"mentions": mentions(("agent", ME + 1), ("person", ME))}

        assert inbox_kind(item(ActivityKind.COMMENT, payload=payload).entry, ME) == (
            InboxKind.COMMENT
        )

    def test_a_mention_shows_as_its_kind_in_the_item(self) -> None:
        mention = item(ActivityKind.COMMENT, "Hi", {"mentions": mentions(("agent", ME))})

        assert inbox_item_json(mention, ME) == common("mention", "Hi")


def by_agent(kind: ActivityKind, agent_id: int, payload: Payload | None = None) -> ActivityEntry:
    """An entry written by an agent."""
    entry = item(kind, payload=payload).entry
    return ActivityEntry(
        id=entry.id,
        kind=kind,
        author=agent_author(agent_id, "Bot", "indigo"),
        text="",
        payload=entry.payload,
        created_at=AT,
    )


def interest(*pairs: tuple[int, InboxKind]) -> tuple[AgentInterest, ...]:
    return tuple(AgentInterest(agent_id, kind) for agent_id, kind in pairs)


# The agents of the board being read: every id the tests below use.
BOARD = frozenset(range(1, 20))


@pytest.mark.unit
class TestInterestedAgents:
    def test_an_agent_of_another_board_is_never_interested(self) -> None:
        payload = {"mentions": mentions(("agent", 30), ("agent", 3))}
        entry = item(ActivityKind.COMMENT, payload=payload).entry

        assert interested_agents(entry, frozenset({31, 5}), BOARD) == interest(
            (3, InboxKind.MENTION), (5, InboxKind.COMMENT)
        )

    def test_a_comment_concerns_the_task_agents_and_the_mentioned_ones(self) -> None:
        payload = {"mentions": mentions(("agent", 9), ("person", 4), ("agent", 3))}
        entry = item(ActivityKind.COMMENT, payload=payload).entry

        assert interested_agents(entry, frozenset({5, 3}), BOARD) == interest(
            (3, InboxKind.MENTION), (5, InboxKind.COMMENT), (9, InboxKind.MENTION)
        )

    @pytest.mark.parametrize("kind", [ActivityKind.APPROVED, ActivityKind.REPLIED])
    def test_an_answer_concerns_the_agent_that_asked_only(self, kind: ActivityKind) -> None:
        entry = item(kind, payload={"request_id": 1, "agent": {"id": 6, "name": "Bot"}}).entry

        assert interested_agents(entry, frozenset({5}), BOARD) == interest(
            (6, InboxKind.APPROVAL_ANSWERED)
        )

    def test_an_assignment_concerns_an_assigned_agent_not_a_person(self) -> None:
        agent = item(ActivityKind.ASSIGNED, payload={"assignee": {"kind": "agent", "id": 8}})
        person = item(ActivityKind.ASSIGNED, payload={"assignee": {"kind": "person", "id": 8}})

        assert interested_agents(agent.entry, frozenset({5}), BOARD) == interest(
            (8, InboxKind.ASSIGNED)
        )
        assert interested_agents(person.entry, frozenset({5}), BOARD) == ()

    @pytest.mark.parametrize("kind", [ActivityKind.CREATED, ActivityKind.EDITED])
    def test_a_description_concerns_the_agents_it_added_only(self, kind: ActivityKind) -> None:
        entry = item(kind, payload={"mentions_added": mentions(("agent", 4))}).entry

        assert interested_agents(entry, frozenset({5}), BOARD) == interest((4, InboxKind.MENTION))

    def test_the_author_is_never_interested(self) -> None:
        payload = {"mentions": mentions(("agent", 3), ("agent", 4))}

        assert interested_agents(
            by_agent(ActivityKind.COMMENT, 3, payload), frozenset({3}), BOARD
        ) == (interest((4, InboxKind.MENTION)))
        assert interested_agents(by_agent(ActivityKind.COMMENT, 3), frozenset({3}), BOARD) == ()


@pytest.mark.unit
class TestInboxEntryJson:
    def test_lists_each_agent_with_its_kind_instead_of_one_kind(self) -> None:
        answer = item(ActivityKind.APPROVED, "Go", {"request_id": 146})
        entry = InboxEntry(change=answer, for_agents=interest((2, InboxKind.APPROVAL_ANSWERED)))
        expected = common("approval_answered", "Go")
        del expected["kind"]

        assert inbox_entry_json(entry) == {
            **expected,
            "for_agents": [{"agent_id": 2, "kind": "approval_answered"}],
            "request_id": 146,
            "answer": "approved",
        }
