import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.setup_banner import FirstWrite, SetupBanner, SetupStage
from apps.boards.usecases import get_setup_banner
from apps.oauth.factories import oauth_connection
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import activity_gateway
from apps.workspaces.factories import MembershipFactory, UserFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestGetSetupBanner:
    def test_a_new_workspace_is_asked_to_connect_its_ai(self) -> None:
        workspace_id = MembershipFactory.create().workspace_id

        assert get_setup_banner.execute(workspace_id) == SetupBanner(SetupStage.CONNECT)

    def test_a_connected_workspace_is_asked_to_send_the_message(self) -> None:
        membership = MembershipFactory.create()
        oauth_connection(membership.workspace_id, membership.user_id)

        assert get_setup_banner.execute(membership.workspace_id) == SetupBanner(SetupStage.TALK)

    def test_a_persons_write_on_a_card_does_not_count(self) -> None:
        task = TaskFactory.create()
        activity_gateway.record(
            task.id, ActivityKind.CREATED, Actor.person(UserFactory.create().id)
        )

        assert get_setup_banner.execute(task.board.workspace_id) == SetupBanner(SetupStage.CONNECT)

    def test_a_workspace_where_an_agent_wrote_shows_nothing(self) -> None:
        task = TaskFactory.create()
        agent = AgentFactory.create(workspace=task.board.workspace)
        activity_gateway.record(task.id, ActivityKind.CREATED, Actor.agent(agent.id))

        assert get_setup_banner.execute(task.board.workspace_id) is None

    def test_the_first_agent_write_after_the_pages_cursor_is_the_done_note(self) -> None:
        task = TaskFactory.create()
        agent = AgentFactory.create(workspace=task.board.workspace)
        entry = activity_gateway.record(task.id, ActivityKind.CREATED, Actor.agent(agent.id))

        banner = get_setup_banner.execute(task.board.workspace_id, since=entry.pk - 1)

        assert banner == SetupBanner(
            SetupStage.DONE,
            first_card=FirstWrite(
                activity_id=entry.pk, task_id=task.pk, board_id=task.board_id, key=task.key
            ),
        )
