import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.tasks._recipient_helpers import directed_request, leave_workspace
from apps.tasks.domain.exceptions import ApprovalRequestNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import answer_approval, get_approval_request, request_approval
from apps.workspaces.factories import MembershipFactory, UserFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestGetApprovalRequest:
    def test_returns_the_request_with_its_state(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        sdr = Actor.agent(AgentFactory.create(workspace_id=workspace_id).id)
        asked = request_approval.execute(sdr, workspace_id, task.id, "Send?", "Send", "e1")

        found = get_approval_request.execute(workspace_id, asked.pk)

        assert (found.id, found.task_id, found.agent_id) == (asked.pk, task.id, sdr.id)
        assert (found.question, found.action_label, found.state) == ("Send?", "Send", "open")
        assert (found.created_at, found.answered_at, found.answered_by) == (
            asked.created_at,
            None,
            None,
        )

    def test_an_answered_request_says_when_and_by_whom(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        sdr = AgentFactory.create(workspace_id=workspace_id, name="SDR")
        asked = request_approval.execute(
            Actor.agent(sdr.id), workspace_id, task.id, "Send?", None, "e1"
        )
        rita = UserFactory.create(first_name="Rita", last_name="Moraes")
        answered = answer_approval.execute(
            Actor.person(rita.pk), workspace_id, asked.pk, False, "Wait."
        )

        found = get_approval_request.execute(workspace_id, asked.pk)

        assert (found.state, found.answer, found.agent_name) == ("replied", "Wait.", "SDR")
        assert found.answered_at == answered.answered_at
        assert found.answered_by is not None
        assert (found.answered_by.kind, found.answered_by.id, found.answered_by.name) == (
            "person",
            rita.pk,
            "Rita Moraes",
        )

    def test_a_superseded_request_reads_as_superseded(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        sdr = Actor.agent(AgentFactory.create(workspace_id=workspace_id).id)
        old = request_approval.execute(sdr, workspace_id, task.id, "Old?", None, "e1")
        request_approval.execute(sdr, workspace_id, task.id, "New?", None, "e2")

        assert get_approval_request.execute(workspace_id, old.pk).state == "superseded"

    def test_a_request_of_another_workspace_reads_as_missing(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        sdr = Actor.agent(AgentFactory.create(workspace_id=workspace_id).id)
        asked = request_approval.execute(sdr, workspace_id, task.id, "Send?", None, "e1")
        outsider = AgentFactory.create()

        with pytest.raises(ApprovalRequestNotFound, match=r"^Approval request not found\.$"):
            get_approval_request.execute(outsider.workspace_id, asked.pk)

    def test_an_unknown_id_reads_as_missing(self, db: None) -> None:
        with pytest.raises(ApprovalRequestNotFound):
            get_approval_request.execute(AgentFactory.create().workspace_id, 999_999)


@pytest.mark.integration
@pytest.mark.django_db
class TestGetApprovalRequestRecipient:
    """K413: `to` is the person asked while they can still answer."""

    def test_names_the_person_asked(self) -> None:
        directed = directed_request()

        details = get_approval_request.execute(directed.workspace_id, directed.request_id)

        assert details.to == directed.person

    def test_an_answered_request_of_someone_gone_names_nobody(self) -> None:
        directed = directed_request()
        anyone = MembershipFactory.create(workspace_id=directed.workspace_id).user_id
        answer_approval.execute(
            Actor.person(anyone), directed.workspace_id, directed.request_id, True, None
        )
        leave_workspace(directed)

        details = get_approval_request.execute(directed.workspace_id, directed.request_id)

        assert (details.state, details.to) == ("approved", None)
