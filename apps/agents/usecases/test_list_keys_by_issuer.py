import pytest

from apps.agents.domain.actors import Actor
from apps.agents.gateways import workspace_token_gateway
from apps.agents.usecases import (
    issue_workspace_token,
    list_keys_by_issuer,
    revoke_workspace_token,
)
from apps.boards.factories import BoardFactory
from apps.oauth.factories import oauth_connection
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListKeysByIssuer:
    def test_groups_the_working_access_keys_by_who_created_them(self) -> None:
        workspace = BoardFactory.create().workspace
        ana, bia = a_person(), a_person()
        claude = issue_workspace_token.execute(workspace.id, "Claude", ana)
        n8n = issue_workspace_token.execute(workspace.id, "n8n", ana)
        codex = issue_workspace_token.execute(workspace.id, "Codex", bia)
        workspace_token_gateway.mark_used(claude.id)

        keys = list_keys_by_issuer.execute(workspace.id)

        assert {person: [(k.id, k.label) for k in rows] for person, rows in keys.items()} == {
            ana.id: [(claude.id, "Claude"), (n8n.id, "n8n")],
            bia.id: [(codex.id, "Codex")],
        }
        assert keys[ana.id][0].last_used_at is not None
        assert keys[ana.id][1].last_used_at is None

    def test_leaves_out_revoked_keys_oauth_connections_and_other_workspaces(self) -> None:
        workspace = BoardFactory.create().workspace
        ana: Actor = a_person()
        gone = issue_workspace_token.execute(workspace.id, "gone", ana)
        revoke_workspace_token.execute(workspace.id, gone.id, ana)
        oauth_connection(workspace.id, ana.id)  # K141.1 already revokes it on removal
        issue_workspace_token.execute(WorkspaceFactory.create().id, "theirs", ana)

        assert list_keys_by_issuer.execute(workspace.id) == {}
