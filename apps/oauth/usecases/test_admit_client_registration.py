from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone
from oauth2_provider.models import Application

from apps.oauth.domain.exceptions import InvalidClientMetadata, RegistrationQuotaExceeded
from apps.oauth.factories import ApplicationFactory
from apps.oauth.usecases import admit_client_registration

CLAUDE = ["https://claude.ai/api/mcp/auth_callback"]
PUBLIC = {"token_endpoint_auth_method": "none"}


def _dcr_clients(count: int, minutes_ago: int = 1) -> None:
    for _ in range(count):
        app = ApplicationFactory.create(registration_source=Application.RegistrationSource.DCR)
        created = timezone.now() - timedelta(minutes=minutes_ago)
        Application.objects.filter(pk=app.pk).update(created=created)


@pytest.mark.integration
@pytest.mark.django_db
class TestAdmitClientRegistration:
    def test_admits_https_and_loopback_redirects_for_the_code_grant(self) -> None:
        assert (
            admit_client_registration.execute(
                {"redirect_uris": [*CLAUDE, "http://127.0.0.1:5555/cb"], **PUBLIC}
            )
            is None
        )

    def test_admits_the_code_grant_with_refresh(self) -> None:
        metadata = {
            "redirect_uris": CLAUDE,
            "grant_types": ["authorization_code", "refresh_token"],
            **PUBLIC,
        }

        assert admit_client_registration.execute(metadata) is None

    @pytest.mark.parametrize(
        "redirect_uris",
        [
            ["http://client.example.com/cb"],
            [*CLAUDE, "myapp://cb"],
            ["https://client.example.com/cb#x"],
            [],
            "https://claude.ai/cb",
            [7],
        ],
    )
    def test_refuses_a_redirect_that_is_not_https_or_loopback(self, redirect_uris: Any) -> None:
        with pytest.raises(InvalidClientMetadata) as refused:
            admit_client_registration.execute({"redirect_uris": redirect_uris})

        assert refused.value.error == "invalid_redirect_uri"

    @pytest.mark.parametrize(
        "grant_types",
        [
            ["client_credentials"],
            ["implicit"],
            ["password"],
            ["authorization_code", "password"],
            ["authorization_code", "client_credentials"],
            ["refresh_token"],
            "x",
        ],
    )
    def test_refuses_any_grant_but_the_code_flow(self, grant_types: Any) -> None:
        # /mcp needs a person behind the token: no client_credentials, and
        # implicit/password are off (RFC 9700).
        with pytest.raises(InvalidClientMetadata) as refused:
            admit_client_registration.execute(
                {"redirect_uris": CLAUDE, "grant_types": grant_types, **PUBLIC}
            )

        assert refused.value.error == "invalid_client_metadata"

    @pytest.mark.parametrize(
        "change",
        [
            {"token_endpoint_auth_method": "client_secret_basic"},
            {"token_endpoint_auth_method": "client_secret_post"},
            {"response_types": ["token"]},
            {"response_types": ["code", "token"]},
            {"response_types": "code"},
            {"token_endpoint_auth_method": None},
        ],
    )
    def test_registers_public_code_flow_clients_only(self, change: dict[str, Any]) -> None:
        # Review of K107.2: a confidential client with a password grant
        # would be a password oracle (invalid_grant vs unauthorized_client).
        with pytest.raises(InvalidClientMetadata) as refused:
            admit_client_registration.execute({"redirect_uris": CLAUDE, **PUBLIC, **change})

        assert refused.value.error == "invalid_client_metadata"

    def test_admits_an_explicit_public_code_client(self) -> None:
        metadata = {
            "redirect_uris": CLAUDE,
            "token_endpoint_auth_method": "none",
            "response_types": ["code"],
        }

        assert admit_client_registration.execute(metadata) is None

    def test_refuses_registrations_past_the_hourly_ceiling(self, settings: Any) -> None:
        settings.OAUTH_DCR_MAX_PER_HOUR = 3
        _dcr_clients(3)

        with pytest.raises(RegistrationQuotaExceeded):
            admit_client_registration.execute({"redirect_uris": CLAUDE, **PUBLIC})

    def test_older_and_manual_clients_do_not_count(self, settings: Any) -> None:
        settings.OAUTH_DCR_MAX_PER_HOUR = 3
        _dcr_clients(2)
        _dcr_clients(5, minutes_ago=61)
        ApplicationFactory.create_batch(5)

        assert admit_client_registration.execute({"redirect_uris": CLAUDE, **PUBLIC}) is None
