from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.dispatches.gateways import queue_gateway
from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks._recipient_helpers import directed_request, leave_board
from apps.tasks.domain.exceptions import (
    ApprovalRequestNotFound,
    ApprovalRequestSuperseded,
    ApprovalRequestWithdrawn,
    CannotAnswerOwnRequest,
    InvalidApprovalAnswer,
)
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskFactory
from apps.tasks.models import ApprovalRequest, TaskAssignee
from apps.tasks.usecases import (
    answer_approval,
    assign_task,
    get_task_card,
    request_approval,
    set_agent_status,
)
from apps.workspaces.factories import MembershipFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _workspace_id(task: "Task") -> int:
    return task.column.board.workspace_id


def _agent(task: "Task") -> Actor:
    # With a webhook: answering wakes the asking agent through it.
    agent = AgentFactory.create(
        workspace_id=_workspace_id(task), webhook_url="https://agent.example/h"
    )
    return Actor.agent(agent.id)


def _person(task: "Task") -> Actor:
    return Actor.person(MembershipFactory.create(workspace_id=_workspace_id(task)).user_id)


def _ask(task: "Task", asker: Actor, event_id: str = "e1") -> int:
    return request_approval.execute(
        asker, _workspace_id(task), task.id, "Send it?", "Send", event_id
    ).pk


def _stored(request_id: int) -> tuple[str, str, int | None, int | None]:
    row = ApprovalRequest.objects.get(pk=request_id)
    return (row.state, row.answer, row.answered_by_person_id, row.answered_by_agent_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestAnswerApproval:
    def test_a_person_approves(self, task: "Task") -> None:
        request_id, ana = _ask(task, _agent(task)), _person(task)

        answered = answer_approval.execute(ana, _workspace_id(task), request_id, True, None)

        assert answered.pk == request_id
        assert _stored(request_id) == ("approved", "", ana.id, None)
        assert ApprovalRequest.objects.get(pk=request_id).answered_at is not None

    def test_approving_clears_waiting_on_you(self, task: "Task") -> None:
        request_id = _ask(task, _agent(task))

        answer_approval.execute(_person(task), _workspace_id(task), request_id, True, None)

        assert get_task_card.execute(_workspace_id(task), task.id).waiting is None

    def test_approving_may_carry_a_note(self, task: "Task") -> None:
        request_id, ana = _ask(task, _agent(task)), _person(task)

        answer_approval.execute(ana, _workspace_id(task), request_id, True, " cc me ")

        assert _stored(request_id) == ("approved", "cc me", ana.id, None)

    def test_a_person_replies(self, task: "Task") -> None:
        request_id, ana = _ask(task, _agent(task)), _person(task)

        answer_approval.execute(ana, _workspace_id(task), request_id, False, "Wait for Monday.")

        assert _stored(request_id) == ("replied", "Wait for Monday.", ana.id, None)

    def test_another_agent_answers(self, task: "Task") -> None:
        request_id, reviewer = _ask(task, _agent(task)), _agent(task)

        answer_approval.execute(reviewer, _workspace_id(task), request_id, True, None)

        assert _stored(request_id) == ("approved", "", None, reviewer.id)

    def test_the_asking_agent_cannot_answer_its_own_request(self, task: "Task") -> None:
        sdr = _agent(task)
        request_id = _ask(task, sdr)

        with pytest.raises(CannotAnswerOwnRequest, match=r"^An agent cannot answer its own"):
            answer_approval.execute(sdr, _workspace_id(task), request_id, True, None)

        assert _stored(request_id) == ("open", "", None, None)

    def test_idempotent_double_approve_records_one_answer(self, task: "Task") -> None:
        request_id, ana = _ask(task, _agent(task)), _person(task)
        answer_approval.execute(ana, _workspace_id(task), request_id, True, "first")
        answered_at = ApprovalRequest.objects.get(pk=request_id).answered_at

        again = answer_approval.execute(ana, _workspace_id(task), request_id, True, "second")

        assert again.pk == request_id
        assert _stored(request_id) == ("approved", "first", ana.id, None)
        assert ApprovalRequest.objects.get(pk=request_id).answered_at == answered_at

    def test_replay_after_someone_else_answered_keeps_the_first_answer(self, task: "Task") -> None:
        request_id, ana, bob = _ask(task, _agent(task)), _person(task), _person(task)
        answer_approval.execute(ana, _workspace_id(task), request_id, False, "Not yet.")

        late = answer_approval.execute(bob, _workspace_id(task), request_id, True, None)

        assert (late.state, late.answer) == ("replied", "Not yet.")
        assert _stored(request_id) == ("replied", "Not yet.", ana.id, None)

    def test_a_superseded_request_cannot_be_answered(self, task: "Task") -> None:
        sdr = _agent(task)
        old, new = _ask(task, sdr, "e1"), _ask(task, sdr, "e2")

        with pytest.raises(ApprovalRequestSuperseded, match=r"^This request was superseded"):
            answer_approval.execute(_person(task), _workspace_id(task), old, True, None)

        assert (_stored(old), _stored(new)) == (
            ("superseded", "", None, None),
            ("open", "", None, None),
        )

    def test_a_withdrawn_request_cannot_be_answered(self, task: "Task") -> None:
        # K109: archiving the agent that asked withdrew it.
        request_id = _ask(task, _agent(task))
        ApprovalRequest.objects.filter(pk=request_id).update(state="withdrawn")

        with pytest.raises(ApprovalRequestWithdrawn, match=r"^This request was withdrawn"):
            answer_approval.execute(_person(task), _workspace_id(task), request_id, True, None)

        assert _stored(request_id) == ("withdrawn", "", None, None)

    def test_a_reply_without_text_changes_nothing(self, task: "Task") -> None:
        request_id = _ask(task, _agent(task))

        with pytest.raises(InvalidApprovalAnswer, match=r"^A reply needs some text\.$"):
            answer_approval.execute(_person(task), _workspace_id(task), request_id, False, " ")

        assert _stored(request_id) == ("open", "", None, None)

    def test_a_request_of_another_workspace_reads_as_missing(self, task: "Task") -> None:
        request_id = _ask(task, _agent(task))
        outsider = AgentFactory.create()

        with pytest.raises(ApprovalRequestNotFound):
            answer_approval.execute(
                Actor.agent(outsider.id), outsider.workspace_id, request_id, True, None
            )

        assert _stored(request_id) == ("open", "", None, None)

    def test_leaves_agent_statuses_alone(self, task: "Task") -> None:
        sdr = _agent(task)
        assign_task.execute(_workspace_id(task), task.id, sdr, actor=sdr)
        set_agent_status.execute(sdr, task.id, AgentStatus.STOPPED)
        request_id = _ask(task, sdr)

        answer_approval.execute(_person(task), _workspace_id(task), request_id, True, None)

        assert TaskAssignee.objects.get(task=task, agent_id=sdr.id).agent_status == "stopped"


@pytest.mark.integration
@pytest.mark.django_db
class TestAnswerApprovalActivity:
    def test_an_approval_records_the_note_and_the_question_it_answers(self, task: "Task") -> None:
        sdr = Actor.agent(AgentFactory.create(workspace_id=_workspace_id(task), name="SDR").id)
        ana = _person(task)
        request_id = _ask(task, sdr)

        answer_approval.execute(ana, _workspace_id(task), request_id, True, "Go ahead")

        assert timeline(task.id)[-1] == (
            "approved",
            ana,
            "Go ahead",
            {
                "request_id": request_id,
                "question": "Send it?",
                "agent": {"id": sdr.id, "name": "SDR"},
            },
        )

    def test_a_reply_by_another_agent_is_recorded_as_replied(self, task: "Task") -> None:
        sdr, reviewer = _agent(task), _agent(task)
        request_id = _ask(task, sdr)

        answer_approval.execute(reviewer, _workspace_id(task), request_id, False, "Not yet")

        assert timeline(task.id)[-1][:3] == ("replied", reviewer, "Not yet")

    def test_idempotent_double_approve_records_one_answer(self, task: "Task") -> None:
        sdr, ana = _agent(task), _person(task)
        request_id = _ask(task, sdr)

        for _ in range(2):
            answer_approval.execute(ana, _workspace_id(task), request_id, True, None)

        assert [entry[0] for entry in timeline(task.id)] == ["approval_requested", "approved"]

    def test_a_failure_after_the_entry_rolls_it_back(
        self, task: "Task", monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sdr, ana = _agent(task), _person(task)
        request_id = _ask(task, sdr)

        def fail(*_: object) -> None:
            raise RuntimeError("queue went away")

        monkeypatch.setattr(queue_gateway, "enqueue_delivery", fail)
        with pytest.raises(RuntimeError):
            answer_approval.execute(ana, _workspace_id(task), request_id, True, None)

        assert (_stored(request_id)[0], activity_count()) == ("open", 1)


def _ask_options(task: "Task", asker: Actor, *, multiple: bool = False) -> int:
    return request_approval.execute(
        asker,
        _workspace_id(task),
        task.id,
        "Which?",
        None,
        "e-options",
        options=["Ship", "Wait", "Drop"],
        multiple=multiple,
    ).pk


def _choices(request_id: int) -> tuple[str, list[str]]:
    row = ApprovalRequest.objects.get(pk=request_id)
    return (row.state, row.choices)


@pytest.mark.integration
@pytest.mark.django_db
class TestAnswerApprovalChoices:
    def test_approving_records_the_chosen_option(self, task: "Task") -> None:
        request_id = _ask_options(task, _agent(task))

        answer_approval.execute(_person(task), _workspace_id(task), request_id, True, None, ["b"])

        assert _choices(request_id) == ("approved", ["B"])

    def test_approving_without_choices_takes_the_recommended_one(self, task: "Task") -> None:
        request_id = _ask_options(task, _agent(task))

        answer_approval.execute(_person(task), _workspace_id(task), request_id, True, None)

        assert _choices(request_id) == ("approved", ["A"])

    def test_multiple_records_every_choice(self, task: "Task") -> None:
        request_id = _ask_options(task, _agent(task), multiple=True)

        answer_approval.execute(
            _person(task), _workspace_id(task), request_id, True, "Both", ["C", "A"]
        )

        assert _choices(request_id) == ("approved", ["A", "C"])

    def test_a_bad_choice_changes_nothing(self, task: "Task") -> None:
        request_id = _ask_options(task, _agent(task))

        with pytest.raises(InvalidApprovalAnswer, match="exactly one"):
            answer_approval.execute(
                _person(task), _workspace_id(task), request_id, True, None, ["A", "B"]
            )

        assert _choices(request_id) == ("open", [])

    def test_a_reply_takes_no_choices(self, task: "Task") -> None:
        request_id = _ask_options(task, _agent(task))

        with pytest.raises(InvalidApprovalAnswer, match="reply takes no choices"):
            answer_approval.execute(
                _person(task), _workspace_id(task), request_id, False, "Hm", ["A"]
            )

        assert _choices(request_id) == ("open", [])

    def test_a_reply_keeps_choices_empty(self, task: "Task") -> None:
        request_id = _ask_options(task, _agent(task))

        answer_approval.execute(_person(task), _workspace_id(task), request_id, False, "None")

        assert _choices(request_id) == ("replied", [])

    def test_choices_on_a_request_without_options_change_nothing(self, task: "Task") -> None:
        request_id = _ask(task, _agent(task))

        with pytest.raises(InvalidApprovalAnswer, match="has no options"):
            answer_approval.execute(
                _person(task), _workspace_id(task), request_id, True, None, ["A"]
            )

        assert _choices(request_id) == ("open", [])

    def test_the_timeline_names_the_chosen_options(self, task: "Task") -> None:
        request_id = _ask_options(task, _agent(task), multiple=True)

        answer_approval.execute(
            _person(task), _workspace_id(task), request_id, True, None, ["A", "C"]
        )

        assert timeline(task.id)[-1][3]["choices"] == [
            {"key": "A", "label": "Ship"},
            {"key": "C", "label": "Drop"},
        ]

    def test_idempotent_second_choice_keeps_the_first(self, task: "Task") -> None:
        request_id = _ask_options(task, _agent(task))
        person = _person(task)

        answer_approval.execute(person, _workspace_id(task), request_id, True, None, ["B"])
        again = answer_approval.execute(person, _workspace_id(task), request_id, True, None, ["C"])

        assert (again.state, again.choices) == ("approved", ["B"])
        assert [entry[0] for entry in timeline(task.id)] == ["approval_requested", "approved"]


@pytest.mark.integration
@pytest.mark.django_db
class TestAnswerApprovalForSomeoneElse:
    """K413 (D1, D3): anyone who opens the board answers a request asked of
    one person; an answer by someone else records whom it answered for."""

    def test_someone_else_answers_for_the_person_asked(self) -> None:
        directed = directed_request()
        rita = Actor.person(MembershipFactory.create(workspace_id=directed.workspace_id).user_id)

        answer_approval.execute(rita, directed.workspace_id, directed.request_id, True, None)

        payload = timeline(directed.task_id)[-1][3]
        assert payload["for"] == {"id": directed.person.id, "name": "Ana Souza"}

    def test_the_person_asked_answers_for_nobody_else(self) -> None:
        directed = directed_request()
        ana = Actor.person(directed.person.id)

        answer_approval.execute(ana, directed.workspace_id, directed.request_id, False, "Not yet")

        assert "for" not in timeline(directed.task_id)[-1][3]

    def test_once_the_person_asked_cannot_answer_it_is_for_anyone(self) -> None:
        directed = directed_request(private=True)
        leave_board(directed)
        owner = MembershipFactory.create(workspace_id=directed.workspace_id, role="owner")

        answer_approval.execute(
            Actor.person(owner.user_id), directed.workspace_id, directed.request_id, True, None
        )

        assert "for" not in timeline(directed.task_id)[-1][3]
