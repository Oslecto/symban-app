import pytest

from apps.agents.gateways import workspace_token_gateway
from apps.oauth.factories import oauth_connection
from apps.workspaces.factories import MembershipFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestHasLiveCredential:
    def test_an_oauth_connection_counts(self) -> None:
        membership = MembershipFactory.create()
        oauth_connection(membership.workspace_id, membership.user_id)

        assert workspace_token_gateway.has_live_credential(membership.workspace_id) is True

    def test_an_access_key_counts(self) -> None:
        membership = MembershipFactory.create()
        workspace_token_gateway.create_token(
            membership.workspace_id, "CI", "smb_ws_ab12", "hash-k320", membership.user_id
        )

        assert workspace_token_gateway.has_live_credential(membership.workspace_id) is True

    def test_a_revoked_one_or_another_workspaces_does_not(self) -> None:
        membership, other = MembershipFactory.create(), MembershipFactory.create()
        token = workspace_token_gateway.create_token(
            membership.workspace_id, "CI", "smb_ws_ab12", "hash-k320", membership.user_id
        )
        workspace_token_gateway.revoke_token(token.pk, membership.user_id)
        oauth_connection(other.workspace_id, other.user_id)

        assert workspace_token_gateway.has_live_credential(membership.workspace_id) is False
