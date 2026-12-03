import pytest

from apps.oauth.domain.discovery import (
    bearer_challenge,
    connect_address,
    is_mcp_resource,
    mcp_resource,
    reaches_mcp,
    resource_metadata_url,
)

BASE = "https://kanban.example.com"


@pytest.mark.unit
class TestUrls:
    def test_the_mcp_resource_is_the_endpoint_under_the_public_base(self) -> None:
        assert mcp_resource(BASE) == "https://kanban.example.com/mcp"

    def test_the_connect_address_is_the_mcp_resource(self) -> None:
        assert connect_address(BASE) == "https://kanban.example.com/mcp"

    def test_there_is_no_connect_address_while_oauth_is_off(self) -> None:
        assert connect_address("") == ""

    def test_the_metadata_url_is_the_path_inserted_form(self) -> None:
        # RFC 9728 section 3.1: the well-known segment goes between the host
        # and the resource's path.
        assert resource_metadata_url(BASE) == (
            "https://kanban.example.com/.well-known/oauth-protected-resource/mcp"
        )


@pytest.mark.unit
class TestIsMcpResource:
    @pytest.mark.parametrize(
        "candidate",
        [
            "https://kanban.example.com/mcp",
            "https://kanban.example.com/mcp/",
            "HTTPS://Kanban.Example.com/mcp",
        ],
    )
    def test_accepts_the_mcp_endpoint_ignoring_case_of_scheme_and_host(
        self, candidate: str
    ) -> None:
        assert is_mcp_resource(candidate, BASE) is True

    @pytest.mark.parametrize(
        "candidate",
        [
            "https://kanban.example.com/MCP",
            "https://kanban.example.com/mcp/tools",
            "https://kanban.example.com",
            "https://evil.example.com/mcp",
            "http://kanban.example.com/mcp",
            "https://kanban.example.com:8443/mcp",
            "https://kanban.example.com/mcp?x=1",
            "",
        ],
    )
    def test_refuses_anything_else(self, candidate: str) -> None:
        assert is_mcp_resource(candidate, BASE) is False


@pytest.mark.unit
class TestReachesMcp:
    def test_a_token_without_resources_reaches_the_only_resource(self) -> None:
        # D7: the client should send `resource`, but this server has one
        # protected resource, so a token without it can only mean /mcp.
        assert reaches_mcp([], BASE) is True

    def test_a_token_for_the_mcp_resource_reaches_it(self) -> None:
        assert reaches_mcp(["https://kanban.example.com/mcp"], BASE) is True

    def test_a_token_naming_any_other_resource_does_not(self) -> None:
        resources = ["https://kanban.example.com/mcp", "https://other.example.com/api"]

        assert reaches_mcp(resources, BASE) is False


@pytest.mark.unit
class TestBearerChallenge:
    def test_points_a_client_without_a_token_at_the_metadata(self) -> None:
        assert bearer_challenge(BASE) == (
            'Bearer realm="Symban", resource_metadata="https://kanban.example.com'
            '/.well-known/oauth-protected-resource/mcp", scope="mcp"'
        )

    def test_names_the_error_for_a_bad_token(self) -> None:
        assert bearer_challenge(BASE, invalid_token=True) == (
            'Bearer realm="Symban", resource_metadata="https://kanban.example.com'
            '/.well-known/oauth-protected-resource/mcp", scope="mcp", error="invalid_token"'
        )

    def test_is_the_plain_realm_while_oauth_is_off(self) -> None:
        # No public base URL (oauth.I001): there is no metadata to point at.
        assert bearer_challenge("") == 'Bearer realm="Symban"'
        assert bearer_challenge("", invalid_token=True) == (
            'Bearer realm="Symban", error="invalid_token"'
        )
