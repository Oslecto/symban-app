"""K116.2: tokens of the kanban.ia schemes end with the deploy. Static agent
and workspace tokens whose prefix is `kia_` are revoked, as the Revoke button
does, so the Agents page stops listing them as live; OAuth access and refresh
tokens (all `kiao_`/`kior_` when the migration runs) are deleted, as revoking
a connection does."""

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from oauth2_provider.models import AccessToken, RefreshToken, set_token_value

from apps.agents.domain.tokens import hash_token
from apps.agents.factories import AgentFactory
from apps.agents.models import AgentToken, WorkspaceToken
from apps.oauth.factories import ApplicationFactory, oauth_connection
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

BEFORE = [("agents", "0015_agent_archived_at")]
AFTER = [("agents", "0016_revoke_kanban_ia_tokens")]
EARLIER = timezone.now() - timedelta(days=3)


def _migrate(targets: list[tuple[str, str]]) -> None:
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)


@pytest.fixture(autouse=True)
def _back_to_latest_schema() -> Iterator[None]:
    # These tests leave the shared test DB at an older migration; later tests
    # expect the current schema.
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _agents(count: int) -> list[Any]:
    """Agents made at the current schema, before migrating back: the Agent
    model has grown columns since 0015 (K219.1, image_id), and rolling back
    keeps the rows. Any: the Agent rows, read only for their id."""
    return [AgentFactory.create() for _ in range(count)]


def _agent_token(agent: Any, prefix: str, revoked_at: Any = None) -> AgentToken:
    # 0016 is data only, and AgentToken has not changed since 0015, so its
    # current model matches the schema at 0015.
    return AgentToken.objects.create(
        agent_id=agent.id,
        prefix=prefix,
        token_hash=hash_token(prefix + "-rest"),
        revoked_at=revoked_at,
    )


def _workspace_token(workspace_id: int, prefix: str) -> WorkspaceToken:
    return WorkspaceToken.objects.create(
        workspace_id=workspace_id, label=prefix, prefix=prefix, token_hash=hash_token(prefix)
    )


def _oauth_pair(connection_row: WorkspaceToken) -> None:
    """An access token and its refresh token, as the token endpoint stores
    them (checksums only: the raw `kiao_`/`kior_` value is not kept)."""
    pair = {
        "application_id": connection_row.oauth_application_id,
        "user_id": connection_row.created_by_id,
    }
    access = AccessToken(**pair, expires=timezone.now() + timedelta(hours=1), scope="mcp")
    set_token_value(access, "kiao_old-access")
    access.save()
    refresh = RefreshToken(**pair, access_token=access)
    set_token_value(refresh, "kior_old-refresh")
    refresh.save()


@pytest.mark.integration
# transaction=True: migrations run real DDL, which cannot happen inside the
# per-test transaction the default django_db marker wraps around each test.
@pytest.mark.django_db(transaction=True)
class TestRevokeKanbanIaTokens:
    def test_revokes_old_static_tokens_and_deletes_oauth_tokens(self) -> None:
        agents = _agents(3)
        _migrate(BEFORE)
        workspace = WorkspaceFactory.create()
        person = MembershipFactory.create(workspace=workspace).user_id
        old_agent = _agent_token(agents[0], "kia_aaaaaa")
        new_agent = _agent_token(agents[1], "sym_bbbbbb")
        revoked_before = _agent_token(agents[2], "kia_cccccc", revoked_at=EARLIER)
        old_workspace = _workspace_token(workspace.id, "kia_dddddd")
        new_workspace = _workspace_token(workspace.id, "sym_eeeeee")
        approved = oauth_connection(workspace.id, person, ApplicationFactory.create())
        _oauth_pair(approved)

        _migrate(AFTER)

        static = [
            *AgentToken.objects.values_list("prefix", "revoked_at"),
            *WorkspaceToken.objects.filter(kind="static").values_list("prefix", "revoked_at"),
        ]
        revoked = {prefix: revoked_at is not None for prefix, revoked_at in static}
        assert revoked == {
            old_agent.prefix: True,
            new_agent.prefix: False,
            revoked_before.prefix: True,
            old_workspace.prefix: True,
            new_workspace.prefix: False,
        }
        assert AgentToken.objects.get(pk=revoked_before.pk).revoked_at == EARLIER
        # No person revoked it: the migration has no actor (see the PR).
        assert WorkspaceToken.objects.get(pk=old_workspace.pk).revoked_by_id is None
        assert (AccessToken.objects.count(), RefreshToken.objects.count()) == (0, 0)
        # The connection stays: approving the client again reuses it.
        assert WorkspaceToken.objects.get(pk=approved.pk).revoked_at is None

    def test_replay_keeps_the_first_revocation(self) -> None:
        (agent,) = _agents(1)
        _migrate(BEFORE)
        old_agent = _agent_token(agent, "kia_aaaaaa")
        _migrate(AFTER)
        first = AgentToken.objects.get(pk=old_agent.pk).revoked_at

        _migrate(BEFORE)
        _migrate(AFTER)

        assert first is not None
        assert AgentToken.objects.get(pk=old_agent.pk).revoked_at == first
        assert AgentToken.objects.count() == 1
