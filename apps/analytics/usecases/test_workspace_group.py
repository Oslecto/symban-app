"""K274: the `workspace` group gets the workspace's name once, through a
group identify recorded with the workspace's first event after analytics
is on (a sign-up, a write on a card), whatever the replays."""

from typing import Any

import pytest
from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.analytics._amplitude_helpers import FakeAmplitude
from apps.analytics._outbox_helpers import recorded
from apps.analytics.domain.events import CARD_WRITTEN, GROUP_IDENTIFY, SIGNUP_COMPLETED
from apps.analytics.domain.signups import SignupCompletion, SignupMethod
from apps.analytics.models import Milestone, OutboxEvent
from apps.analytics.usecases import record_signup_completed, send_event
from apps.boards._column_helpers import new_board
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory


class Workspace:
    """Workspace "Acme" with a board and its owner."""

    def __init__(self) -> None:
        workspace_id = WorkspaceFactory.create(name="Acme").id
        self.id, _, self.columns = new_board(workspace_id, "Roadmap")
        self.owner_id = MembershipFactory.create(workspace_id=self.id, role=Role.OWNER).user_id

    def write(self) -> None:
        create_task.execute(
            self.id, self.columns[0], TaskData(title="T"), actor=Actor.person(self.owner_id)
        )

    def sign_up(self) -> None:
        record_signup_completed.execute(
            SignupCompletion(
                person_id=self.owner_id,
                workspace_id=self.id,
                method=SignupMethod.PUBLIC,
                workspace_owner=True,
            )
        )


@pytest.fixture
def workspace(db: None) -> Workspace:
    return Workspace()


def _identified() -> list[dict[str, Any]]:
    return recorded(GROUP_IDENTIFY)


class Refused(Exception):
    pass


@pytest.mark.integration
@pytest.mark.django_db
class TestWorkspaceGroup:
    def test_the_first_write_names_the_workspace_under_its_writer(
        self, workspace: Workspace, amplitude_on: str
    ) -> None:
        workspace.write()

        [payload] = _identified()
        assert {
            key: payload.get(key) for key in ("user_id", "device_id", "groups", "group_properties")
        } == {
            "user_id": str(workspace.owner_id),
            "device_id": None,
            "groups": {"workspace": str(workspace.id)},
            "group_properties": {"name": "Acme"},
        }

    def test_a_sign_up_names_its_workspace(self, workspace: Workspace, amplitude_on: str) -> None:
        workspace.sign_up()

        [payload] = _identified()
        assert payload["group_properties"] == {"name": "Acme"}
        assert len(recorded(SIGNUP_COMPLETED)) == 1

    def test_idempotent_a_workspace_is_named_once_whatever_comes_next(
        self, workspace: Workspace, amplitude_on: str
    ) -> None:
        workspace.sign_up()
        workspace.write()
        workspace.write()

        assert len(_identified()) == 1
        assert len(recorded(CARD_WRITTEN)) == 2

    def test_replay_of_an_agents_write_names_the_workspace_once(
        self, workspace: Workspace, amplitude_on: str
    ) -> None:
        agent = Actor.agent(AgentFactory.create(workspace_id=workspace.id).id)
        event = agent_event(agent.id, "create-1")
        for _ in range(2):
            create_task.execute(
                workspace.id, workspace.columns[0], TaskData(title="T"), event, actor=agent
            )

        [payload] = _identified()
        assert payload["user_id"] == str(workspace.owner_id)

    def test_each_workspace_is_named_on_its_own(self, db: None, amplitude_on: str) -> None:
        first, second = Workspace(), Workspace()

        first.write()
        second.write()

        assert [payload["groups"]["workspace"] for payload in _identified()] == [
            str(first.id),
            str(second.id),
        ]

    def test_with_analytics_off_nothing_is_claimed_so_turning_it_on_names_it(
        self, workspace: Workspace, settings: Any
    ) -> None:
        workspace.write()
        assert not Milestone.objects.exists()

        settings.AMPLITUDE_API_KEY = "amp_test_key_k274"  # pragma: allowlist secret
        workspace.write()

        assert len(_identified()) == 1

    def test_rolls_back_with_the_write_so_the_next_one_names_it(
        self, workspace: Workspace, amplitude_on: str
    ) -> None:
        with pytest.raises(Refused), transaction.atomic():
            workspace.write()
            raise Refused()
        assert not OutboxEvent.objects.exists()

        workspace.write()

        assert len(_identified()) == 1

    def test_amplitude_gets_the_group_identify_as_recorded(
        self, workspace: Workspace, fake_amplitude: FakeAmplitude
    ) -> None:
        workspace.write()
        [payload] = _identified()
        row = OutboxEvent.objects.get(payload__event_type=GROUP_IDENTIFY)

        send_event.execute(row.pk)
        send_event.execute(row.pk)

        assert fake_amplitude.events == [payload]
