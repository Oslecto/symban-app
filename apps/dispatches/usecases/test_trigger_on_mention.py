"""The mention wake-up (K115.4), through the use cases the UI and the MCP
tools share: add_comment, update_task and create_task. A new mention of an
agent wakes it with `task.mentioned`, without assigning it; a mention of a
person dispatches nothing."""

import json
import uuid
from collections.abc import Callable

import pytest
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.dispatches._dispatch_helpers import FakeWebhook, agent_with_webhook
from apps.dispatches._routing_helpers import Workspace
from apps.dispatches.domain.events import DispatchEvent, event_id
from apps.dispatches.domain.outcomes import HttpResponse
from apps.dispatches.usecases import deliver_dispatch, list_deliveries
from apps.tasks._mention_helpers import cast, token
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import InvalidMention
from apps.tasks.usecases import add_comment, create_task, list_task_assignees, update_task
from core.rich_text import MentionRef


def _agent(agent_id: int) -> MentionRef:
    return MentionRef("agent", agent_id)


def _events(agent_id: int) -> list[tuple[str, int | None]]:
    return [(d.event, d.task_id) for d in list_deliveries.execute(agent_id)]


@pytest.fixture
def ws() -> Workspace:
    return Workspace()


@pytest.mark.integration
@pytest.mark.django_db
class TestMentionWakeUp:
    def test_a_comment_mentioning_an_agent_wakes_it_once(self, ws: Workspace) -> None:
        add_comment.execute(
            ws.id, ws.task.id, f"look {token(_agent(ws.worker.id))}", actor=ws.person
        )

        assert _events(ws.worker.id) == [("task.mentioned", ws.task.id)]

    def test_the_agent_gets_the_post_with_the_raw_text_and_named_mentions(
        self,
        ws: Workspace,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        fake_webhook: Callable[..., FakeWebhook],
    ) -> None:
        fake = fake_webhook(HttpResponse(204))
        text = f"look {token(_agent(ws.worker.id), 'Old label')}"

        with django_capture_on_commit_callbacks(execute=True):
            entry = add_comment.execute(ws.id, ws.task.id, text, actor=ws.person)
        [delivery] = list_deliveries.execute(ws.worker.id)
        deliver_dispatch.execute(uuid.UUID(delivery.dispatch_id))

        [(url, body, headers)] = fake.calls
        payload = json.loads(body)
        assert url == ws.worker.webhook_url
        assert headers["X-Symban-Event"] == "task.mentioned"
        assert payload["event"] == "task.mentioned"
        assert payload["activity"]["id"] == entry.id
        assert payload["activity"]["text"] == text
        assert payload["activity"]["payload"]["mentions"] == [
            {"kind": "agent", "id": ws.worker.id, "name": ws.worker.name}
        ]
        assert payload["mcp"] == {"tool": "get_task", "arguments": {"task_id": ws.task.id}}

    def test_mentioning_does_not_assign(self, ws: Workspace) -> None:
        add_comment.execute(ws.id, ws.task.id, token(_agent(ws.worker.id)), actor=ws.person)

        assert list_task_assignees.execute(ws.id, ws.task.column.board_id) == {}

    def test_an_agent_mentioning_itself_is_not_woken(self, ws: Workspace) -> None:
        me = Actor.agent(ws.worker.id)

        add_comment.execute(ws.id, ws.task.id, f"note to {token(_agent(me.id))}", actor=me)

        assert _events(ws.worker.id) == []

    def test_mentioning_a_person_dispatches_nothing(self, ws: Workspace) -> None:
        who = cast(ws.task.column.board)

        add_comment.execute(ws.id, ws.task.id, token(who.member), actor=ws.person)

        assert ws.rows() == []

    def test_an_archived_agent_is_refused_and_not_woken(self, ws: Workspace) -> None:
        who = cast(ws.task.column.board)

        with pytest.raises(InvalidMention):
            add_comment.execute(ws.id, ws.task.id, token(who.archived_agent), actor=ws.person)

        assert ws.rows() == []

    def test_several_agents_in_one_comment_get_one_delivery_each(self, ws: Workspace) -> None:
        other = agent_with_webhook(ws.task)
        text = f"{token(_agent(ws.worker.id))} {token(_agent(other.id))} {token(_agent(other.id))}"

        add_comment.execute(ws.id, ws.task.id, text, actor=ws.person)

        assert (_events(ws.worker.id), _events(other.id)) == (
            [("task.mentioned", ws.task.id)],
            [("task.mentioned", ws.task.id)],
        )

    def test_replay_add_comment_mention_dispatches_once(self, ws: Workspace) -> None:
        author = agent_with_webhook(ws.task)
        event = agent_event(author.id, "mention-wake-1")
        text = f"cc {token(_agent(ws.worker.id))}"

        for _ in range(2):
            add_comment.execute(ws.id, ws.task.id, text, actor=Actor.agent(author.id), event=event)

        assert _events(ws.worker.id) == [("task.mentioned", ws.task.id)]

    def test_a_new_task_mentioning_an_agent_wakes_it(self, ws: Workspace) -> None:
        task = create_task.execute(
            ws.id,
            ws.task.column_id,
            TaskData(title="New", description=f"for {token(_agent(ws.worker.id))}"),
            actor=ws.person,
        )

        assert _events(ws.worker.id) == [("task.mentioned", task.id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestDescriptionEdits:
    def _edit(self, ws: Workspace, description: str) -> None:
        update_task.execute(ws.id, ws.task.id, TaskEdit(description=description), actor=ws.person)

    def test_a_new_mention_in_an_edit_wakes_only_the_new_agent(self, ws: Workspace) -> None:
        other = agent_with_webhook(ws.task)
        self._edit(ws, f"{token(_agent(ws.worker.id))}")
        self._edit(ws, f"{token(_agent(ws.worker.id))} and {token(_agent(other.id))}")

        assert (_events(ws.worker.id), _events(other.id)) == (
            [("task.mentioned", ws.task.id)],
            [("task.mentioned", ws.task.id)],
        )

    def test_editing_without_a_new_mention_does_not_wake(self, ws: Workspace) -> None:
        self._edit(ws, f"{token(_agent(ws.worker.id))}")

        self._edit(ws, f"{token(_agent(ws.worker.id))}, now with more words")

        assert _events(ws.worker.id) == [("task.mentioned", ws.task.id)]

    def test_idempotent_update_task_same_description_no_wake_up(self, ws: Workspace) -> None:
        for _ in range(2):
            self._edit(ws, f"{token(_agent(ws.worker.id))}")

        assert _events(ws.worker.id) == [("task.mentioned", ws.task.id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestWorkspaceRouting:
    def test_on_sends_one_event_to_the_manager_with_the_mentioned_targets(
        self, ws: Workspace
    ) -> None:
        other = agent_with_webhook(ws.task)
        ws.turn(on=True)
        text = f"{token(_agent(ws.worker.id))} {token(_agent(other.id))}"

        entry = add_comment.execute(ws.id, ws.task.id, text, actor=ws.person)

        [mentioned] = [row for row in ws.rows() if row.event == "task.mentioned"]
        assert (mentioned.subscription_id, mentioned.agent_id) == (
            ws.subscription.pk,
            ws.manager.id,
        )
        assert mentioned.event_id == event_id(DispatchEvent.TASK_MENTIONED, entry.id)
        assert mentioned.payload["target_agents"] == [
            {"id": ws.worker.id, "name": ws.worker.name},
            {"id": other.id, "name": other.name},
        ]
        assert (_events(ws.worker.id), _events(other.id)) == ([], [])

    def test_replay_on_sends_the_event_once(self, ws: Workspace) -> None:
        author = agent_with_webhook(ws.task)
        ws.turn(on=True)
        event = agent_event(author.id, "mention-wake-ws")

        for _ in range(2):
            add_comment.execute(
                ws.id,
                ws.task.id,
                token(_agent(ws.worker.id)),
                actor=Actor.agent(author.id),
                event=event,
            )

        assert [row.event for row in ws.rows()].count("task.mentioned") == 1

    def test_the_manager_mentioning_sends_nothing(self, ws: Workspace) -> None:
        ws.turn(on=True)
        manager = Actor.agent(ws.manager.id)

        add_comment.execute(ws.id, ws.task.id, token(_agent(ws.worker.id)), actor=manager)

        assert ws.rows() == []

    @pytest.mark.parametrize("who", ["itself", "a_person"])
    def test_on_a_mention_waking_no_agent_sends_no_mention_event(
        self, ws: Workspace, who: str
    ) -> None:
        ws.turn(on=True)
        me = Actor.agent(ws.worker.id)
        mention = _agent(me.id) if who == "itself" else cast(ws.task.column.board).member

        add_comment.execute(ws.id, ws.task.id, token(mention), actor=me)

        assert [row.event for row in ws.rows()] == ["comment.added"]
