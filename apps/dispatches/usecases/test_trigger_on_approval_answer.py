"""The approval-answer trigger (#27), through the answer_approval use case
the UI's wait box and the MCP approve/reply tools share."""

from uuid import UUID

import pytest

from apps.agents.domain.actors import Actor
from apps.dispatches._dispatch_helpers import agent_with_webhook, sent_activity
from apps.dispatches.gateways import delivery_gateway
from apps.dispatches.usecases import list_deliveries
from apps.tasks.domain.exceptions import ApprovalRequestSuperseded
from apps.tasks.domain.timeline import entry_json
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import answer_approval, list_activity, request_approval
from apps.workspaces.factories import MembershipFactory

EVENT = "approval.answered"


class Asked:
    """An agent waiting on a person, on one task."""

    def __init__(self) -> None:
        self.task = TaskFactory.create()
        self.sdr = agent_with_webhook(self.task)
        self.ws = self.sdr.workspace_id
        self.person = Actor.person(MembershipFactory.create(workspace_id=self.ws).user_id)
        self.request_id = self.ask("Send the email?", "e1")

    def ask(self, question: str, event_id: str) -> int:
        return request_approval.execute(
            Actor.agent(self.sdr.id), self.ws, self.task.id, question, None, event_id
        ).pk

    def answer(self, actor: Actor, approve: bool = True, text: str | None = None) -> None:
        answer_approval.execute(actor, self.ws, self.request_id, approve, text)

    def deliveries(self, agent_id: int | None = None) -> list[tuple[str, int | None]]:
        return [(d.event, d.task_id) for d in list_deliveries.execute(agent_id or self.sdr.id)]


@pytest.fixture
def asked(db: None) -> Asked:
    return Asked()


@pytest.mark.integration
@pytest.mark.django_db
class TestTriggerOnApprovalAnswer:
    def test_a_person_approving_wakes_the_asking_agent_once(self, asked: Asked) -> None:
        asked.answer(asked.person)

        assert asked.deliveries() == [(EVENT, asked.task.id)]

    def test_a_reply_wakes_it_too(self, asked: Asked) -> None:
        asked.answer(asked.person, approve=False, text="Use the other template.")

        assert asked.deliveries() == [(EVENT, asked.task.id)]

    def test_idempotent_a_second_answer_does_not_dispatch_again(self, asked: Asked) -> None:
        asked.answer(asked.person, text="one")
        asked.answer(asked.person, text="two")

        assert asked.deliveries() == [(EVENT, asked.task.id)]

    def test_another_agent_answering_wakes_only_the_asking_agent(self, asked: Asked) -> None:
        reviewer = agent_with_webhook(asked.task)

        asked.answer(Actor.agent(reviewer.id))

        assert asked.deliveries() == [(EVENT, asked.task.id)]
        assert asked.deliveries(reviewer.id) == []

    def test_answering_a_superseded_request_dispatches_nothing(self, asked: Asked) -> None:
        asked.ask("New question?", "e2")

        with pytest.raises(ApprovalRequestSuperseded):
            asked.answer(asked.person)

        assert asked.deliveries() == []

    def test_the_dispatch_points_the_agent_at_the_answer(self, asked: Asked) -> None:
        asked.answer(asked.person)

        (delivery,) = list_deliveries.execute(asked.sdr.id)
        payload = delivery_payload(delivery.dispatch_id)
        assert payload["mcp"] == {
            "tool": "get_approval_request",
            "arguments": {"request_id": asked.request_id},
        }

    def test_the_payload_carries_the_answer_entry(self, asked: Asked) -> None:
        asked.answer(asked.person, approve=False, text="Use the other template.")

        replied = list_activity.execute(asked.ws, asked.task.id)[-1]
        assert (replied.kind, replied.text) == ("replied", "Use the other template.")
        assert sent_activity(asked.sdr.id) == [entry_json(replied)]

    def test_the_payload_carries_the_chosen_options(self, asked: Asked) -> None:
        # K269 (Review on #347): the woken agent reads the choice, by key and
        # label, from the approval.answered delivery itself.
        request_id = request_approval.execute(
            Actor.agent(asked.sdr.id),
            asked.ws,
            asked.task.id,
            "Which?",
            None,
            "e2",
            options=["Ship", "Wait", "Drop"],
            multiple=True,
        ).pk

        answer_approval.execute(asked.person, asked.ws, request_id, True, None, ["c", "A"])

        [activity] = sent_activity(asked.sdr.id)
        assert activity["kind"] == "approved"
        assert activity["payload"]["choices"] == [
            {"key": "A", "label": "Ship"},
            {"key": "C", "label": "Drop"},
        ]


def delivery_payload(dispatch_id: str) -> dict[str, object]:
    row = delivery_gateway.find(UUID(dispatch_id))
    assert row is not None
    return row.payload
