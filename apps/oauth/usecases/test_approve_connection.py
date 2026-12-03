import secrets
from datetime import timedelta

import pytest
from django.utils import timezone
from oauth2_provider.models import Application, Grant

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import CredentialsNeedAPerson
from apps.agents.models import WorkspaceToken
from apps.dispatches._routing_helpers import Workspace
from apps.oauth.domain.exceptions import NoCodeIssued, UnknownClient
from apps.oauth.factories import ApplicationFactory
from apps.oauth.usecases import approve_connection


@pytest.fixture
def ws(db: None) -> Workspace:
    workspace = Workspace()
    workspace.turn(on=True)
    return workspace


def _approve(ws: Workspace, app: Application, actor: Actor) -> "WorkspaceToken":
    """As the consent screen calls it: the toolkit has just stored a code."""
    since = timezone.now()
    if not actor.is_agent:
        _code(app, actor.id)
    return approve_connection.execute(ws.id, app.client_id, actor, code_since=since)


def _code(app: Application, user_id: int) -> None:
    Grant.objects.create(
        application=app,
        user_id=user_id,
        code=secrets.token_urlsafe(20),
        expires=timezone.now() + timedelta(seconds=60),
        redirect_uri=app.redirect_uris,
        scope="mcp",
    )


def _issued(ws: Workspace) -> list[tuple[str, int | None]]:
    return [
        (row.event, row.payload["change"]["subject"]["id"])
        for row in ws.rows()
        if row.event == "workspace_token.issued"
    ]


@pytest.mark.integration
class TestApproveConnection:
    def test_creates_the_connection_for_the_client_and_the_person(self, ws: Workspace) -> None:
        app = ApplicationFactory.create(name="  Claude  ")

        connection = _approve(ws, app, ws.person)

        row = WorkspaceToken.objects.get()
        assert connection.id == row.id
        assert (row.workspace_id, row.kind, row.label) == (ws.id, "oauth", "Claude")
        assert (row.oauth_application_id, row.created_by_id) == (app.pk, ws.person.id)
        assert (row.prefix, row.token_hash, row.revoked_at) == (None, None, None)
        # Published like a token issued by hand (D5), by label and id only.
        assert _issued(ws) == [("workspace_token.issued", row.id)]

    def test_idempotent_approve_twice_keeps_one_connection(self, ws: Workspace) -> None:
        # D11: approving the same client again (REQUEST_APPROVAL_PROMPT=force
        # shows the screen every time) reuses the connection: one row, one event.
        app = ApplicationFactory.create()

        first = _approve(ws, app, ws.person)
        second = _approve(ws, app, ws.person)

        assert first.id == second.id
        assert WorkspaceToken.objects.count() == 1
        assert _issued(ws) == [("workspace_token.issued", first.id)]

    def test_after_a_revocation_a_new_approval_is_a_new_connection(self, ws: Workspace) -> None:
        app = ApplicationFactory.create()
        first = _approve(ws, app, ws.person)
        WorkspaceToken.objects.filter(id=first.id).update(revoked_at=timezone.now())

        second = _approve(ws, app, ws.person)

        assert second.id != first.id
        assert _issued(ws) == [
            ("workspace_token.issued", first.id),
            ("workspace_token.issued", second.id),
        ]

    def test_an_unsafe_client_name_gets_the_fallback_label(self, ws: Workspace) -> None:
        app = ApplicationFactory.create(name="Cla‮ude")

        connection = _approve(ws, app, ws.person)

        assert connection.label == "OAuth client"

    def test_no_stored_code_means_no_connection(self, ws: Workspace) -> None:
        # Re-review of #193: only a code the toolkit stored during this
        # approval proves it accepted the request; an older one does not.
        app = ApplicationFactory.create()
        _code(app, ws.person.id)
        since = timezone.now()

        with pytest.raises(NoCodeIssued):
            approve_connection.execute(ws.id, app.client_id, ws.person, code_since=since)

        assert WorkspaceToken.objects.count() == 0
        assert _issued(ws) == []

    def test_an_unknown_client_cannot_be_approved(self, ws: Workspace) -> None:
        with pytest.raises(UnknownClient):
            approve_connection.execute(
                ws.id, "no-such-client", ws.person, code_since=timezone.now()
            )

        assert WorkspaceToken.objects.count() == 0

    def test_an_agent_cannot_approve_one(self, ws: Workspace) -> None:
        app = ApplicationFactory.create()

        with pytest.raises(CredentialsNeedAPerson):
            _approve(ws, app, Actor.agent(ws.worker.id))

        assert WorkspaceToken.objects.count() == 0
