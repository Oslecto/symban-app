"""K107.3: listing a workspace's OAuth connections and revoking one (D19)."""

import pytest
from oauth2_provider.models import AccessToken, Grant, RefreshToken
from oauthlib.common import generate_token

from apps.agents.domain.exceptions import InvalidToken
from apps.agents.models import WorkspaceToken
from apps.agents.usecases import authenticate_token, issue_workspace_token, revoke_workspace_token
from apps.dispatches._routing_helpers import Workspace
from apps.oauth.factories import (
    ApplicationFactory,
    access_token,
    authorization_code,
    oauth_connection,
    pkce_pair,
)
from apps.oauth.usecases import list_oauth_connections
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory


@pytest.fixture
def ws(db: None) -> Workspace:
    workspace = Workspace()
    workspace.turn(on=True)
    return workspace


def _refresh_token(connection: WorkspaceToken) -> None:
    token = AccessToken.objects.filter(
        application_id=connection.oauth_application_id, user_id=connection.created_by_id
    ).first()
    RefreshToken.objects.create(
        application_id=connection.oauth_application_id,
        user_id=connection.created_by_id,
        token=generate_token(),
        access_token=token,
    )


def _revoked_events(ws: Workspace) -> list[int]:
    return [
        row.payload["change"]["subject"]["id"]
        for row in ws.rows()
        if row.event == "workspace_token.revoked"
    ]


@pytest.mark.integration
class TestRevokeAnOAuthConnection:
    def test_ends_the_connection_and_deletes_its_tokens_and_codes(self, ws: Workspace) -> None:
        connection = oauth_connection(ws.id, ws.person.id)
        raw = access_token(connection)
        _refresh_token(connection)
        authorization_code(connection, pkce_pair()[1])

        revoke_workspace_token.execute(ws.id, connection.id, ws.person)

        row = WorkspaceToken.objects.get(id=connection.id)
        assert (row.revoked_by_id, row.revoked_at is not None) == (ws.person.id, True)
        assert (
            AccessToken.objects.count(),
            RefreshToken.objects.count(),
            Grant.objects.count(),
        ) == (
            0,
            0,
            0,
        )
        with pytest.raises(InvalidToken):
            authenticate_token.execute(raw)
        assert _revoked_events(ws) == [connection.id]

    def test_leaves_other_people_and_clients_alone(self, ws: Workspace) -> None:
        app = ApplicationFactory.create()
        mine = oauth_connection(ws.id, ws.person.id, app)
        other_person = MembershipFactory.create(workspace_id=ws.id).user_id
        theirs = oauth_connection(ws.id, other_person, app)
        other_client = oauth_connection(ws.id, ws.person.id)
        access_token(mine)
        their_raw = access_token(theirs)
        other_raw = access_token(other_client)

        revoke_workspace_token.execute(ws.id, mine.id, ws.person)

        assert authenticate_token.execute(their_raw).credential_id == theirs.id
        assert authenticate_token.execute(other_raw).credential_id == other_client.id

    def test_replay_revoke_oauth_publishes_one_event(self, ws: Workspace) -> None:
        connection = oauth_connection(ws.id, ws.person.id)

        revoke_workspace_token.execute(ws.id, connection.id, ws.person)
        revoke_workspace_token.execute(ws.id, connection.id, ws.person)

        assert _revoked_events(ws) == [connection.id]
        assert WorkspaceToken.objects.get(id=connection.id).revoked_by_id == ws.person.id


@pytest.mark.integration
class TestListOAuthConnections:
    def test_lists_the_live_connections_with_who_approved_them(self, ws: Workspace) -> None:
        first = oauth_connection(ws.id, ws.person.id)
        gone = oauth_connection(ws.id, ws.person.id)
        revoke_workspace_token.execute(ws.id, gone.id, ws.person)
        last = oauth_connection(ws.id, ws.person.id)
        issue_workspace_token.execute(ws.id, "static", ws.person)
        oauth_connection(WorkspaceFactory.create().id, ws.person.id)

        connections = list_oauth_connections.execute(ws.id)

        assert [c.id for c in connections] == [first.id, last.id]
        assert [(c.created_by_id, c.kind) for c in connections] == [
            (ws.person.id, "oauth"),
            (ws.person.id, "oauth"),
        ]
