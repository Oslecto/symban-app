from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.exceptions import AgentNotFound, InvalidToken
from apps.agents.domain.tokens import hash_token
from apps.agents.factories import AgentFactory
from apps.agents.models import AgentToken
from apps.agents.usecases import (
    archive_agent,
    authenticate_token,
    generate_agent_token,
    revoke_agent_token,
    unarchive_agent,
)
from apps.workspaces.factories import WorkspaceFactory, a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent


@pytest.fixture
def agent(db: None) -> "Agent":
    return AgentFactory.create()


@pytest.mark.integration
@pytest.mark.django_db
class TestGenerateAgentToken:
    def test_returns_a_raw_token_and_stores_only_its_hash(self, agent: "Agent") -> None:
        raw = generate_agent_token.execute(agent.workspace_id, agent.id)

        token = AgentToken.objects.get(agent=agent)
        assert raw.startswith("sym_") and len(raw) > 40
        assert (token.token_hash, token.prefix) == (hash_token(raw), raw[:10])
        stored = [token.prefix, token.token_hash]
        assert raw not in stored

    def test_the_raw_token_authenticates_as_the_agent(self, agent: "Agent") -> None:
        raw = generate_agent_token.execute(agent.workspace_id, agent.id)

        assert authenticate_token.execute(raw).agent_id == agent.id

    def test_regenerating_revokes_the_previous_token(self, agent: "Agent") -> None:
        old = generate_agent_token.execute(agent.workspace_id, agent.id)

        new = generate_agent_token.execute(agent.workspace_id, agent.id)

        assert new != old
        assert authenticate_token.execute(new).agent_id == agent.id
        with pytest.raises(InvalidToken):
            authenticate_token.execute(old)
        assert AgentToken.objects.filter(agent=agent, revoked_at__isnull=True).count() == 1

    def test_rejects_an_agent_of_another_workspace(self, agent: "Agent") -> None:
        other = WorkspaceFactory.create()

        with pytest.raises(AgentNotFound):
            generate_agent_token.execute(other.id, agent.id)

        assert AgentToken.objects.count() == 0


@pytest.mark.integration
@pytest.mark.django_db
class TestRevokeAgentToken:
    def test_revoked_token_fails_authentication(self, agent: "Agent") -> None:
        raw = generate_agent_token.execute(agent.workspace_id, agent.id)

        revoke_agent_token.execute(agent.workspace_id, agent.id)

        with pytest.raises(InvalidToken, match=r"^Invalid or revoked token\.$"):
            authenticate_token.execute(raw)
        assert AgentToken.objects.get(agent=agent).revoked_at is not None

    def test_idempotent_revoke_keeps_the_first_revocation_time(self, agent: "Agent") -> None:
        generate_agent_token.execute(agent.workspace_id, agent.id)
        revoke_agent_token.execute(agent.workspace_id, agent.id)
        first = AgentToken.objects.get(agent=agent).revoked_at

        revoke_agent_token.execute(agent.workspace_id, agent.id)

        assert list(AgentToken.objects.values_list("revoked_at", flat=True)) == [first]

    def test_rejects_an_agent_of_another_workspace(self, agent: "Agent") -> None:
        generate_agent_token.execute(agent.workspace_id, agent.id)

        with pytest.raises(AgentNotFound):
            revoke_agent_token.execute(WorkspaceFactory.create().id, agent.id)

        assert AgentToken.objects.get(agent=agent).revoked_at is None


@pytest.mark.integration
@pytest.mark.django_db
class TestAuthenticateAgentToken:
    def test_rejects_an_unknown_token(self, agent: "Agent") -> None:
        generate_agent_token.execute(agent.workspace_id, agent.id)

        with pytest.raises(InvalidToken):
            authenticate_token.execute("sym_not-a-real-token")

    def test_records_when_the_token_was_last_used(self, agent: "Agent") -> None:
        raw = generate_agent_token.execute(agent.workspace_id, agent.id)

        authenticate_token.execute(raw)

        assert AgentToken.objects.get(agent=agent).last_used_at is not None

    def test_an_archived_agent_token_fails_until_it_is_restored(self, agent: "Agent") -> None:
        # K109: kept, not revoked, so a restore brings it back.
        raw = generate_agent_token.execute(agent.workspace_id, agent.id)
        archive_agent.execute(agent.workspace_id, agent.id, actor=a_person())

        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)

        assert AgentToken.objects.get(agent=agent).revoked_at is None
        unarchive_agent.execute(agent.workspace_id, agent.id, actor=a_person())
        assert authenticate_token.execute(raw).agent_id == agent.id
