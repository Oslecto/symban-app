from datetime import timedelta

import pytest
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application

from apps.oauth.factories import ApplicationFactory, access_token, oauth_connection
from apps.oauth.usecases import sweep_oauth_clients
from apps.workspaces.factories import MembershipFactory


def _registered(days_ago: int, name: str) -> Application:
    app = ApplicationFactory.create(
        name=name, registration_source=Application.RegistrationSource.DCR
    )
    Application.objects.filter(pk=app.pk).update(created=timezone.now() - timedelta(days=days_ago))
    return app


@pytest.mark.integration
@pytest.mark.django_db
class TestSweepOAuthClients:
    def test_deletes_only_old_registered_clients_nobody_connected(self) -> None:
        member = MembershipFactory.create()
        _registered(8, "abandoned")
        connected = _registered(30, "connected")
        oauth_connection(member.workspace_id, member.user_id, connected)
        _registered(2, "recent")
        ApplicationFactory.create(name="manual")

        deleted = sweep_oauth_clients.execute()

        assert deleted == 1
        assert sorted(Application.objects.values_list("name", flat=True)) == [
            "connected",
            "manual",
            "recent",
        ]

    def test_clears_expired_tokens(self) -> None:
        member = MembershipFactory.create()
        connection = oauth_connection(member.workspace_id, member.user_id)
        access_token(connection, expires_in=-60)
        live = access_token(connection)

        sweep_oauth_clients.execute()

        assert AccessToken.objects.count() == 1
        assert live.startswith("symo_")

    def test_replay_sweep_deletes_nothing_more(self) -> None:
        # A scheduled sweep recomputes its targets: a second run is a no-op.
        _registered(8, "abandoned")
        assert sweep_oauth_clients.execute() == 1

        assert sweep_oauth_clients.execute() == 0
        assert Application.objects.count() == 0
