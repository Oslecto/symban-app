from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.tasks._activity_helpers import timeline
from apps.tasks._status_via_helpers import oauth_auth, token_auth
from apps.tasks.domain.exceptions import AgentNotAssigned, InvalidComment, OnlyAgentsHaveStatus
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Activity, TaskAssignee
from apps.tasks.usecases import assign_task, set_agent_status
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory
from core import request_credential

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


def _assigned_agent(task: "Task") -> Actor:
    workspace_id = task.column.board.workspace_id
    agent = Actor.agent(AgentFactory.create(workspace_id=workspace_id).id)
    assign_task.execute(workspace_id, task.id, agent, actor=agent)
    return agent


def _status_of(task: "Task", agent: Actor) -> str:
    return TaskAssignee.objects.get(task=task, agent_id=agent.id).agent_status


@pytest.mark.integration
@pytest.mark.django_db
class TestSetAgentStatus:
    def test_sets_the_calling_agents_status(self, task: "Task") -> None:
        coder = _assigned_agent(task)

        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        assert _status_of(task, coder) == "working"

    def test_leaves_another_agents_status_alone(self, task: "Task") -> None:
        coder, reviewer = _assigned_agent(task), _assigned_agent(task)
        set_agent_status.execute(reviewer, task.id, AgentStatus.STOPPED)

        set_agent_status.execute(coder, task.id, AgentStatus.ERROR)

        assert (_status_of(task, coder), _status_of(task, reviewer)) == ("error", "stopped")

    def test_can_go_back_to_none(self, task: "Task") -> None:
        coder = _assigned_agent(task)
        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        set_agent_status.execute(coder, task.id, AgentStatus.NONE)

        assert _status_of(task, coder) == "none"

    def test_replay_ends_in_the_same_state(self, task: "Task") -> None:
        coder = _assigned_agent(task)

        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)
        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        rows = TaskAssignee.objects.filter(task=task).values_list("agent_id", "agent_status")
        assert list(rows) == [(coder.id, "working")]

    def test_rejects_an_agent_not_assigned_to_the_task(self, task: "Task") -> None:
        coder = _assigned_agent(task)
        outsider = Actor.agent(AgentFactory.create(workspace=task.column.board.workspace).id)

        with pytest.raises(AgentNotAssigned, match=r"^This agent is not assigned to the task\.$"):
            set_agent_status.execute(outsider, task.id, AgentStatus.WORKING)

        assert _status_of(task, coder) == "none"

    def test_rejects_a_person(self, task: "Task") -> None:
        workspace = task.column.board.workspace
        person = Actor.person(MembershipFactory.create(workspace=workspace).user_id)
        assign_task.execute(workspace.id, task.id, person, actor=person)

        with pytest.raises(OnlyAgentsHaveStatus, match=r"^Only an agent can set its status"):
            set_agent_status.execute(person, task.id, AgentStatus.WORKING)

        assert TaskAssignee.objects.get(task=task).agent_status == "none"


@pytest.mark.integration
@pytest.mark.django_db
class TestSetMyStatusActivity:
    def test_records_the_change_by_the_agent(self, task: "Task") -> None:
        workspace_id = task.column.board.workspace_id
        coder = Actor.agent(AgentFactory.create(workspace_id=workspace_id, name="Coder").id)
        assign_task.execute(workspace_id, task.id, coder, actor=coder)

        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        assert timeline(task.id)[1:] == [
            (
                "status_changed",
                coder,
                "",
                {"agent": {"id": coder.id, "name": "Coder"}, "from": "none", "to": "working"},
            )
        ]

    def test_replay_records_one_entry(self, task: "Task") -> None:
        coder = _assigned_agent(task)

        for _ in range(2):
            set_agent_status.execute(coder, task.id, AgentStatus.STOPPED)

        assert [entry[0] for entry in timeline(task.id)] == ["assigned", "status_changed"]

    def test_the_message_is_the_entrys_text(self, task: "Task") -> None:
        coder = _assigned_agent(task)

        set_agent_status.execute(coder, task.id, AgentStatus.STOPPED, " Need the API key \n")

        assert timeline(task.id)[-1][2] == "Need the API key"

    def test_a_message_that_is_too_long_changes_nothing(self, task: "Task") -> None:
        coder = _assigned_agent(task)

        with pytest.raises(InvalidComment):
            set_agent_status.execute(coder, task.id, AgentStatus.WORKING, "x" * 15001)

        assert _status_of(task, coder) == "none"


def _changed_at(task: "Task", agent: Actor) -> object:
    return TaskAssignee.objects.get(task=task, agent_id=agent.id).agent_status_changed_at


def _newest_status_entry_at(task: "Task") -> object:
    return Activity.objects.filter(task=task, kind="status_changed").latest("pk").created_at


@pytest.mark.integration
@pytest.mark.django_db
class TestStatusSince:
    """K70: when the agent's status last changed, for `status_since`."""

    def test_an_agent_just_assigned_has_no_change_yet(self, task: "Task") -> None:
        coder = _assigned_agent(task)

        assert _changed_at(task, coder) is None

    def test_a_change_stamps_the_time_of_its_timeline_entry(self, task: "Task") -> None:
        coder = _assigned_agent(task)

        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        assert _changed_at(task, coder) == _newest_status_entry_at(task)

    def test_replay_of_the_same_status_keeps_it(self, task: "Task") -> None:
        coder = _assigned_agent(task)
        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)
        first = _changed_at(task, coder)

        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        assert _changed_at(task, coder) == first
        assert first is not None

    def test_a_new_status_moves_it(self, task: "Task") -> None:
        coder = _assigned_agent(task)
        set_agent_status.execute(coder, task.id, AgentStatus.WORKING)
        first = _changed_at(task, coder)

        set_agent_status.execute(coder, task.id, AgentStatus.STOPPED)

        assert _changed_at(task, coder) == _newest_status_entry_at(task)
        assert _changed_at(task, coder) != first


def _via_of(task: "Task", agent: Actor) -> int | None:
    return TaskAssignee.objects.get(task=task, agent_id=agent.id).agent_status_via_id


@pytest.mark.integration
@pytest.mark.django_db
class TestStatusVia:
    """K240: the connection a status was set through, kept with the status."""

    def test_an_oauth_connection_is_kept_with_the_status(self, task: "Task") -> None:
        coder = _assigned_agent(task)
        auth = oauth_auth(task.column.board.workspace_id)

        with request_credential.bound(auth):
            set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        assert _via_of(task, coder) == auth.credential_id

    def test_a_workspace_token_is_kept_with_the_status(self, task: "Task") -> None:
        coder = _assigned_agent(task)
        auth = token_auth(task.column.board.workspace_id, "Claude desktop")

        with request_credential.bound(auth):
            set_agent_status.execute(coder, task.id, AgentStatus.ERROR)

        assert _via_of(task, coder) == auth.credential_id

    def test_an_agent_token_keeps_none(self, task: "Task") -> None:
        coder = _assigned_agent(task)
        auth = AuthContext.for_agent_token(task.column.board.workspace_id, 41, coder.id)

        with request_credential.bound(auth):
            set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        assert _via_of(task, coder) is None

    def test_a_change_through_no_connection_clears_the_previous_one(self, task: "Task") -> None:
        coder = _assigned_agent(task)
        with request_credential.bound(oauth_auth(task.column.board.workspace_id)):
            set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        set_agent_status.execute(coder, task.id, AgentStatus.STOPPED)

        assert _via_of(task, coder) is None

    def test_a_connection_of_another_workspace_is_never_kept(self, task: "Task") -> None:
        coder = _assigned_agent(task)
        foreign = oauth_auth(WorkspaceFactory.create().pk)

        with request_credential.bound(foreign):
            set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        assert (_status_of(task, coder), _via_of(task, coder)) == ("working", None)

    def test_replay_through_another_connection_keeps_the_first(self, task: "Task") -> None:
        # Mirror state: the same status again changes nothing, its "via"
        # included, and records no second entry.
        coder = _assigned_agent(task)
        workspace_id = task.column.board.workspace_id
        first, second = oauth_auth(workspace_id), oauth_auth(workspace_id)
        with request_credential.bound(first):
            set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        with request_credential.bound(second):
            set_agent_status.execute(coder, task.id, AgentStatus.WORKING)

        assert _via_of(task, coder) == first.credential_id
        assert Activity.objects.filter(task=task, kind="status_changed").count() == 1
