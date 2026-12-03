"""K327: /.well-known/mcp-registry-auth, the public key the official MCP
registry reads to verify that the publisher owns the domain."""

from typing import Any

import pytest
from django.test import Client

PATH = "/.well-known/mcp-registry-auth"
RECORD = "v=MCPv1; k=ed25519; p=dGVzdC1vbmx5LW5vdC1hLXJlYWwta2V5"


@pytest.mark.integration
@pytest.mark.django_db
class TestMcpRegistryAuth:
    def test_serves_the_record_as_plain_text(self, client: Client, settings: Any) -> None:
        settings.MCP_REGISTRY_AUTH = RECORD

        response = client.get(PATH, HTTP_ACCEPT="text/plain")

        assert response.status_code == 200
        assert response["Content-Type"] == "text/plain; charset=utf-8"
        assert response.content.decode() == RECORD

    def test_head_answers_like_get(self, client: Client, settings: Any) -> None:
        settings.MCP_REGISTRY_AUTH = RECORD

        response = client.head(PATH)

        assert response.status_code == 200
        assert response["Content-Type"] == "text/plain; charset=utf-8"

    def test_serves_the_record_without_surrounding_whitespace(
        self, client: Client, settings: Any
    ) -> None:
        settings.MCP_REGISTRY_AUTH = f"  {RECORD}\n"

        assert client.get(PATH).content.decode() == RECORD

    def test_not_found_when_the_variable_is_unset(self, client: Client, settings: Any) -> None:
        # No override: base.py's default, what an absent variable gives.
        assert settings.MCP_REGISTRY_AUTH == ""

        assert client.get(PATH).status_code == 404

    @pytest.mark.parametrize("value", ["", "  "])
    def test_not_found_when_the_variable_is_empty(
        self, client: Client, settings: Any, value: str
    ) -> None:
        settings.MCP_REGISTRY_AUTH = value

        assert client.get(PATH).status_code == 404

    def test_anonymous_gets_it_without_a_redirect(self, settings: Any) -> None:
        settings.MCP_REGISTRY_AUTH = RECORD

        response = Client().get(PATH)

        assert response.status_code == 200
        assert response.content.decode() == RECORD

    @pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
    def test_other_methods_are_not_allowed(self, settings: Any, method: str) -> None:
        settings.MCP_REGISTRY_AUTH = RECORD
        # CSRF on, as in production: the test client skips it by default and
        # would hide a 403 answered before the view.
        client = Client(enforce_csrf_checks=True)

        assert getattr(client, method)(PATH).status_code == 405
