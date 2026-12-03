import pytest
from django.test import override_settings

from apps.agents.domain.exceptions import WebhookHostNotAllowed, WebhookHostUnresolvable
from apps.agents.usecases import resolve_webhook_address
from apps.conftest import PUBLIC_ADDRESS

URL = "https://agent.example.com/hooks/kanban"


@pytest.mark.integration
class TestResolveWebhookAddress:
    def test_returns_the_validated_address_to_connect_to(
        self, fake_dns: dict[str, list[str]]
    ) -> None:
        fake_dns["agent.example.com"] = ["93.184.215.20", "93.184.215.21"]

        assert resolve_webhook_address.execute(URL) == "93.184.215.20"

    @pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "10.0.0.1", "::1"])
    def test_refuses_a_name_that_resolves_to_a_non_public_address(
        self, fake_dns: dict[str, list[str]], address: str
    ) -> None:
        fake_dns["agent.example.com"] = [address]

        with pytest.raises(WebhookHostNotAllowed):
            resolve_webhook_address.execute(URL)

    def test_send_time_check_catches_a_name_rebound_after_save(
        self, fake_dns: dict[str, list[str]]
    ) -> None:
        # Public when the URL was saved, then the owner of the name points it
        # at loopback: the sender asks again and is refused.
        assert resolve_webhook_address.execute(URL) == PUBLIC_ADDRESS
        fake_dns["agent.example.com"] = ["127.0.0.1"]

        with pytest.raises(WebhookHostNotAllowed):
            resolve_webhook_address.execute(URL)

    @pytest.mark.parametrize(
        "url", ["http://127.0.0.1:8765/", "http://localhost:8765/", "http://169.254.169.254/"]
    )
    def test_refuses_a_local_url_without_resolving_it(
        self, fake_dns: dict[str, list[str]], url: str
    ) -> None:
        fake_dns["localhost"] = [PUBLIC_ADDRESS]  # Even if DNS lied about it.

        with pytest.raises(WebhookHostNotAllowed):
            resolve_webhook_address.execute(url)

    def test_reports_an_unresolvable_host(self, fake_dns: dict[str, list[str]]) -> None:
        fake_dns["agent.example.com"] = []

        with pytest.raises(WebhookHostUnresolvable):
            resolve_webhook_address.execute(URL)

    def test_the_dev_flag_lets_local_hosts_through(self, fake_dns: dict[str, list[str]]) -> None:
        fake_dns["localhost"] = ["127.0.0.1"]

        with override_settings(WEBHOOK_ALLOW_PRIVATE_HOSTS=True):
            address = resolve_webhook_address.execute("http://localhost:8765/")

        assert address == "127.0.0.1"
