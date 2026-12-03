from typing import Any

import pytest
from oauth2_provider.models import Application
from oauth2_provider.oauth2_validators import OAuth2Validator
from oauthlib.common import Request

from apps.oauth.factories import ApplicationFactory
from apps.oauth.validators import McpOAuth2Validator


def _request(app: Application) -> Request:
    request = Request("https://kanban.example.com/oauth/token/")
    request.client = app
    return request


@pytest.mark.integration
@pytest.mark.django_db
class TestValidateGrantType:
    """Review of K107.2: the allowlist must refuse a grant even where the
    toolkit alone would serve it, so loosening ALLOWED_GRANT_TYPES fails here."""

    @pytest.mark.parametrize(
        ("grant_type", "dot_grant"),
        [
            ("password", Application.GRANT_PASSWORD),
            ("client_credentials", Application.GRANT_CLIENT_CREDENTIALS),
        ],
    )
    def test_refuses_a_grant_the_toolkit_would_serve(
        self, settings: Any, grant_type: str, dot_grant: str
    ) -> None:
        # The toolkit's own RFC 9700 gate off: only our allowlist stands.
        settings.OAUTH2_PROVIDER = {
            **settings.OAUTH2_PROVIDER,
            "COMPLIANT_BCP_RFC9700_PASSWORD_GRANT": False,
        }
        app = ApplicationFactory.create(
            client_type=Application.CLIENT_CONFIDENTIAL, authorization_grant_type=dot_grant
        )
        args = (app.client_id, grant_type, app, _request(app))

        assert OAuth2Validator().validate_grant_type(*args) is True  # the toolkit alone
        assert McpOAuth2Validator().validate_grant_type(*args) is False

    @pytest.mark.parametrize("grant_type", ["authorization_code", "refresh_token"])
    def test_serves_the_code_flow(self, grant_type: str) -> None:
        app = ApplicationFactory.create()

        assert (
            McpOAuth2Validator().validate_grant_type(app.client_id, grant_type, app, _request(app))
            is True
        )
