import pytest
from django.utils import timezone
from pytest_django import DjangoAssertNumQueries

from apps.agents._archive_helpers import World
from apps.agents.domain.entities import AgentCard
from apps.agents.factories import AgentFactory
from apps.agents.usecases import (
    archive_agent,
    authenticate_token,
    generate_agent_token,
    list_agent_cards,
    revoke_agent_token,
    set_agent_webhook,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestListAgentCards:
    def test_shows_each_agent_with_the_prefix_of_its_working_token(self) -> None:
        workspace = WorkspaceFactory.create()
        coder = AgentFactory.create(workspace=workspace, name="Coder", color="blue")
        sdr = AgentFactory.create(workspace=workspace, name="SDR", color="pink")
        AgentFactory.create(name="Not mine")
        generate_agent_token.execute(workspace.id, coder.id)
        raw = generate_agent_token.execute(workspace.id, coder.id)
        generate_agent_token.execute(workspace.id, sdr.id)
        revoke_agent_token.execute(workspace.id, sdr.id)
        secret = set_agent_webhook.execute(
            workspace.id, coder.id, "https://coder.example/h", "Bearer abc"
        )
        assert secret is not None

        cards = list_agent_cards.execute(workspace.id)

        assert cards == [
            AgentCard(
                id=coder.id,
                name="Coder",
                color="blue",
                token_prefix=raw[:10],
                token_last_used_at=None,
                webhook_url="https://coder.example/h",
                webhook_secret_prefix=secret[:12],
                has_webhook_authorization=True,
                board_id=coder.board_id,
                board_name=coder.board.name,
            ),
            AgentCard(
                id=sdr.id,
                name="SDR",
                color="pink",
                token_prefix=None,
                token_last_used_at=None,
                webhook_url="",
                webhook_secret_prefix=None,
                has_webhook_authorization=False,
                board_id=sdr.board_id,
                board_name=sdr.board.name,
            ),
        ]

    def test_says_when_the_working_token_was_last_used(self) -> None:
        # K64: agent tokens are legacy; the page shows when one was last used
        # so a person can tell its MCP client has moved before revoking it.
        workspace = WorkspaceFactory.create()
        agent = AgentFactory.create(workspace=workspace)
        raw = generate_agent_token.execute(workspace.id, agent.id)
        before = timezone.now()
        authenticate_token.execute(raw)
        after = timezone.now()

        (card,) = list_agent_cards.execute(workspace.id)

        assert card.token_last_used_at is not None
        assert before <= card.token_last_used_at <= after

    def test_reads_every_agent_in_four_queries(
        self, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        workspace = WorkspaceFactory.create()
        for _ in range(4):
            generate_agent_token.execute(workspace.id, AgentFactory.create(workspace=workspace).id)

        # Agents, tokens, and since K109.3 open task and open request counts.
        with django_assert_num_queries(4):
            list_agent_cards.execute(workspace.id)

    def test_says_when_an_agent_was_archived(self) -> None:
        # K109.3: the page lists archived agents apart, to restore them.
        workspace = WorkspaceFactory.create()
        AgentFactory.create(workspace=workspace, name="Coder")
        retired = AgentFactory.create(workspace=workspace, name="Retired")
        archive_agent.execute(workspace.id, retired.id, actor=a_person())
        retired.refresh_from_db()

        cards = list_agent_cards.execute(workspace.id)

        assert [(c.name, c.archived_at) for c in cards] == [
            ("Coder", None),
            ("Retired", retired.archived_at),
        ]


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveCounts:
    """K109.3: what the Archive confirmation says will happen."""

    def test_counts_what_archiving_would_release(self) -> None:
        world = World()

        cards = {c.id: c for c in list_agent_cards.execute(world.workspace_id)}

        coder, ceo = cards[world.coder.pk], cards[world.ceo.pk]
        assert (coder.open_task_count, coder.open_request_count) == (2, 1)
        assert (ceo.open_task_count, ceo.open_request_count) == (0, 1)

    def test_the_counts_match_what_archiving_releases(self) -> None:
        world = World()
        card = next(
            c for c in list_agent_cards.execute(world.workspace_id) if c.id == world.coder.pk
        )

        result = archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        assert (card.open_task_count, card.open_request_count) == (
            len(result.unassigned_task_ids),
            len(result.withdrawn_request_ids),
        )

    def test_counts_in_fixed_queries_whatever_the_number_of_agents(
        self, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        world = World()
        AgentFactory.create(board=world.board)

        # agents, tokens, open task counts, open request counts.
        with django_assert_num_queries(4):
            list_agent_cards.execute(world.workspace_id)
