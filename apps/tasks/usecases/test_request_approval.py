from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentNotFound, InvalidEventId
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardMemberFactory
from apps.tasks._activity_helpers import timeline
from apps.tasks.domain.exceptions import (
    ApprovalRecipientNotAllowed,
    InvalidApprovalRequest,
    OnlyAgentsRequestApproval,
    TaskNotFound,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.models import ApprovalRequest
from apps.tasks.usecases import request_approval
from apps.workspaces.factories import MembershipFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _agent(task: "Task") -> Actor:
    return Actor.agent(AgentFactory.create(workspace=task.column.board.workspace).id)


def _rows(task: "Task") -> list[tuple[str, str, str]]:
    return list(
        ApprovalRequest.objects.filter(task=task)
        .order_by("pk")
        .values_list("question", "action_label", "state")
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestApproval:
    def test_opens_a_request_on_the_task_as_the_agent(self, task: "Task") -> None:
        sdr = _agent(task)

        request = request_approval.execute(
            sdr, task.column.board.workspace_id, task.id, " Send the email? ", "Send", "e1"
        )

        stored = ApprovalRequest.objects.get(pk=request.pk)
        assert (stored.task_id, stored.agent_id) == (task.id, sdr.id)
        assert _rows(task) == [("Send the email?", "Send", "open")]

    def test_the_action_label_defaults_to_approve(self, task: "Task") -> None:
        request_approval.execute(
            _agent(task), task.column.board.workspace_id, task.id, "Go?", None, "e1"
        )

        assert _rows(task) == [("Go?", "Approve", "open")]

    def test_supersedes_the_open_request_of_the_task(self, task: "Task") -> None:
        sdr, workspace_id = _agent(task), task.column.board.workspace_id
        first = request_approval.execute(sdr, workspace_id, task.id, "Old?", None, "e1")

        second = request_approval.execute(sdr, workspace_id, task.id, "New?", None, "e2")

        assert _rows(task) == [("Old?", "Approve", "superseded"), ("New?", "Approve", "open")]
        assert ApprovalRequest.objects.get(state="open").pk == second.pk != first.pk

    def test_another_agent_supersedes_too(self, task: "Task") -> None:
        workspace_id = task.column.board.workspace_id
        request_approval.execute(_agent(task), workspace_id, task.id, "Old?", None, "e1")

        request_approval.execute(_agent(task), workspace_id, task.id, "New?", None, "e1")

        assert [state for _, _, state in _rows(task)] == ["superseded", "open"]

    def test_leaves_other_tasks_alone(self, task: "Task") -> None:
        sdr, workspace_id = _agent(task), task.column.board.workspace_id
        other = TaskFactory.create(column=task.column)
        request_approval.execute(sdr, workspace_id, other.id, "Other?", None, "e1")

        request_approval.execute(sdr, workspace_id, task.id, "This?", None, "e2")

        assert _rows(other) == [("Other?", "Approve", "open")]

    def test_replay_with_the_same_event_id_opens_one_request(self, task: "Task") -> None:
        sdr, workspace_id = _agent(task), task.column.board.workspace_id

        first = request_approval.execute(sdr, workspace_id, task.id, "Send?", None, "e1")
        second = request_approval.execute(sdr, workspace_id, task.id, "Send?", None, "e1")

        assert second.pk == first.pk
        assert _rows(task) == [("Send?", "Approve", "open")]

    def test_replay_after_a_newer_request_does_not_supersede_it(self, task: "Task") -> None:
        sdr, workspace_id = _agent(task), task.column.board.workspace_id
        first = request_approval.execute(sdr, workspace_id, task.id, "Old?", None, "e1")
        request_approval.execute(sdr, workspace_id, task.id, "New?", None, "e2")

        replay = request_approval.execute(sdr, workspace_id, task.id, "Old?", None, "e1")

        assert replay.pk == first.pk
        assert _rows(task) == [("Old?", "Approve", "superseded"), ("New?", "Approve", "open")]

    def test_a_failed_call_does_not_use_up_its_event_id(self, task: "Task") -> None:
        sdr, workspace_id = _agent(task), task.column.board.workspace_id
        with pytest.raises(TaskNotFound):
            request_approval.execute(sdr, workspace_id, task.id + 1000, "Send?", None, "e1")

        request_approval.execute(sdr, workspace_id, task.id, "Send?", None, "e1")

        assert _rows(task) == [("Send?", "Approve", "open")]

    def test_rejects_a_task_of_another_workspace(self, task: "Task") -> None:
        outsider = AgentFactory.create()

        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            request_approval.execute(
                Actor.agent(outsider.id), outsider.workspace_id, task.id, "Send?", None, "e1"
            )

        assert _rows(task) == []

    def test_rejects_an_agent_of_another_workspace(self, task: "Task") -> None:
        outsider = AgentFactory.create()

        with pytest.raises(AgentNotFound):
            request_approval.execute(
                Actor.agent(outsider.id),
                task.column.board.workspace_id,
                task.id,
                "Send?",
                None,
                "e1",
            )

        assert _rows(task) == []

    def test_rejects_a_blank_question(self, task: "Task") -> None:
        with pytest.raises(InvalidApprovalRequest, match=r"^The question is required\.$"):
            request_approval.execute(
                _agent(task), task.column.board.workspace_id, task.id, "  ", None, "e1"
            )

        assert _rows(task) == []

    def test_rejects_a_blank_event_id(self, task: "Task") -> None:
        with pytest.raises(InvalidEventId, match=r"^event_id is required\.$"):
            request_approval.execute(
                _agent(task), task.column.board.workspace_id, task.id, "Go?", None, " "
            )

        assert _rows(task) == []

    def test_rejects_a_person(self, task: "Task") -> None:
        workspace = task.column.board.workspace
        person = Actor.person(MembershipFactory.create(workspace=workspace).user_id)

        with pytest.raises(OnlyAgentsRequestApproval, match=r"^Only an agent can request"):
            request_approval.execute(person, workspace.id, task.id, "Go?", None, "e1")

        assert _rows(task) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestApprovalActivity:
    def test_records_the_question_by_the_agent(self, task: "Task") -> None:
        sdr = _agent(task)
        workspace_id = task.column.board.workspace_id

        request = request_approval.execute(sdr, workspace_id, task.id, "Send it?", "Send", "e1")

        assert timeline(task.id) == [
            (
                "approval_requested",
                sdr,
                "Send it?",
                {"request_id": request.pk, "action_label": "Send", "superseded_request_id": None},
            )
        ]

    def test_asking_again_names_the_request_it_supersedes(self, task: "Task") -> None:
        sdr = _agent(task)
        workspace_id = task.column.board.workspace_id
        first = request_approval.execute(sdr, workspace_id, task.id, "Send it?", None, "e1")

        request_approval.execute(sdr, workspace_id, task.id, "Send now?", None, "e2")

        assert timeline(task.id)[1][3]["superseded_request_id"] == first.pk

    def test_replay_records_one_entry(self, task: "Task") -> None:
        sdr = _agent(task)
        workspace_id = task.column.board.workspace_id

        for _ in range(2):
            request_approval.execute(sdr, workspace_id, task.id, "Send it?", None, "e1")

        assert len(timeline(task.id)) == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestApprovalOptions:
    def test_stores_the_options_and_multiple(self, task: "Task") -> None:
        request = request_approval.execute(
            _agent(task),
            task.column.board.workspace_id,
            task.id,
            "Which?",
            None,
            "e1",
            options=[" Ship it ", "Wait"],
            multiple=True,
        )

        stored = ApprovalRequest.objects.get(pk=request.pk)
        assert (stored.options, stored.multiple, stored.choices) == (["Ship it", "Wait"], True, [])

    def test_names_the_options_in_the_timeline(self, task: "Task") -> None:
        request_approval.execute(
            _agent(task),
            task.column.board.workspace_id,
            task.id,
            "Which?",
            None,
            "e1",
            options=["Ship it", "Wait"],
        )

        payload = timeline(task.id)[-1][3]
        assert (payload["options"], payload["multiple"]) == (["Ship it", "Wait"], False)

    def test_invalid_options_open_nothing(self, task: "Task") -> None:
        with pytest.raises(InvalidApprovalRequest, match="2 to 6 options"):
            request_approval.execute(
                _agent(task),
                task.column.board.workspace_id,
                task.id,
                "Which?",
                None,
                "e1",
                options=["Only one"],
            )

        assert _rows(task) == []

    def test_replay_with_options_opens_one_request(self, task: "Task") -> None:
        sdr, workspace_id = _agent(task), task.column.board.workspace_id

        first, second = (
            request_approval.execute(
                sdr, workspace_id, task.id, "Which?", None, "e1", options=["A1", "B1"]
            )
            for _ in range(2)
        )

        assert first.pk == second.pk
        assert list(ApprovalRequest.objects.values_list("options", flat=True)) == [["A1", "B1"]]


def _private_board_member(task: "Task") -> int:
    """A person of the workspace added to the task's board, made private:
    they open it only while they stay a member of the board (K395)."""
    board = task.column.board
    board.visibility = "private"
    board.save(update_fields=["visibility"])
    person_id = MembershipFactory.create(workspace=board.workspace).user_id
    BoardMemberFactory.create(board=board, person_id=person_id)
    return person_id


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestApprovalRecipient:
    """K413: an agent may ask one person who opens the task's board."""

    def test_without_a_recipient_anyone_is_asked(self, task: "Task") -> None:
        request = request_approval.execute(
            _agent(task), task.column.board.workspace_id, task.id, "Go?", None, "e1"
        )

        assert ApprovalRequest.objects.get(pk=request.pk).recipient_id is None
        assert "to" not in timeline(task.id)[-1][3]

    def test_asks_the_person_and_names_them_in_the_timeline(self, task: "Task") -> None:
        ana = MembershipFactory.create(
            workspace=task.column.board.workspace, user__first_name="Ana", user__last_name="Souza"
        ).user_id

        request = request_approval.execute(
            _agent(task),
            task.column.board.workspace_id,
            task.id,
            "Go?",
            None,
            "e1",
            to_person_id=ana,
        )

        assert ApprovalRequest.objects.get(pk=request.pk).recipient_id == ana
        assert timeline(task.id)[-1][3]["to"] == {"id": ana, "name": "Ana Souza"}

    def test_asks_a_member_of_a_private_board(self, task: "Task") -> None:
        person_id = _private_board_member(task)

        request = request_approval.execute(
            _agent(task),
            task.column.board.workspace_id,
            task.id,
            "Go?",
            None,
            "e1",
            to_person_id=person_id,
        )

        assert ApprovalRequest.objects.get(pk=request.pk).recipient_id == person_id

    def test_refuses_a_person_who_does_not_open_the_board(self, task: "Task") -> None:
        task.column.board.visibility = "private"
        task.column.board.save(update_fields=["visibility"])
        outsider = MembershipFactory.create(workspace=task.column.board.workspace).user_id

        with pytest.raises(ApprovalRecipientNotAllowed, match=rf"^Cannot ask person {outsider}:"):
            request_approval.execute(
                _agent(task),
                task.column.board.workspace_id,
                task.id,
                "Go?",
                None,
                "e1",
                to_person_id=outsider,
            )

        assert _rows(task) == []
        assert timeline(task.id) == []

    def test_refuses_a_person_of_another_workspace(self, task: "Task") -> None:
        stranger = MembershipFactory.create().user_id

        with pytest.raises(ApprovalRecipientNotAllowed):
            request_approval.execute(
                _agent(task),
                task.column.board.workspace_id,
                task.id,
                "Go?",
                None,
                "e1",
                to_person_id=stranger,
            )

        assert _rows(task) == []

    def test_refuses_a_deactivated_person(self, task: "Task") -> None:
        gone = MembershipFactory.create(
            workspace=task.column.board.workspace, user__is_active=False
        ).user_id

        with pytest.raises(ApprovalRecipientNotAllowed):
            request_approval.execute(
                _agent(task),
                task.column.board.workspace_id,
                task.id,
                "Go?",
                None,
                "e1",
                to_person_id=gone,
            )

        assert _rows(task) == []

    def test_a_refused_recipient_does_not_use_up_the_event_id(self, task: "Task") -> None:
        sdr, workspace_id = _agent(task), task.column.board.workspace_id
        with pytest.raises(ApprovalRecipientNotAllowed):
            request_approval.execute(
                sdr, workspace_id, task.id, "Go?", None, "e1", to_person_id=999_999
            )

        request_approval.execute(sdr, workspace_id, task.id, "Go?", None, "e1")

        assert _rows(task) == [("Go?", "Approve", "open")]

    def test_replay_keeps_the_first_recipient(self, task: "Task") -> None:
        sdr, workspace = _agent(task), task.column.board.workspace
        ana = MembershipFactory.create(workspace=workspace).user_id
        bia = MembershipFactory.create(workspace=workspace).user_id

        first = request_approval.execute(
            sdr, workspace.id, task.id, "Go?", None, "e1", to_person_id=ana
        )
        replay = request_approval.execute(
            sdr, workspace.id, task.id, "Go?", None, "e1", to_person_id=bia
        )

        assert replay.pk == first.pk
        assert list(ApprovalRequest.objects.values_list("recipient_id", "state")) == [(ana, "open")]
        assert len(timeline(task.id)) == 1
