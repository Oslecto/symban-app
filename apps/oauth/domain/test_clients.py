from typing import Any

import pytest

from apps.oauth.domain.clients import (
    FALLBACK_CLIENT_NAME,
    authorization_request_problem,
    connection_label,
    is_allowed_redirect_uri,
    redirect_host,
    with_issuer,
)


@pytest.mark.unit
class TestIsAllowedRedirectUri:
    @pytest.mark.parametrize(
        "uri",
        [
            "https://claude.ai/api/mcp/auth_callback",
            "https://client.example.com:8443/cb?x=1",
            "http://127.0.0.1:33418/callback",
            "http://[::1]:8080/cb",
            "http://localhost:7777/cb",
            "http://LOCALHOST/cb",
        ],
    )
    def test_accepts_https_and_loopback_http(self, uri: str) -> None:
        # D14 / RFC 8252: http only for a client on the person's own machine.
        assert is_allowed_redirect_uri(uri) is True

    @pytest.mark.parametrize(
        "uri",
        [
            "http://client.example.com/cb",
            "http://127.0.0.2/cb",
            "http://localhost.evil.com/cb",
            "myapp://callback",
            "javascript:alert(1)",
            "https://client.example.com/cb#frag",
            "https://*.example.com/cb",
            "https:///cb",
            "https://user:pass@client.example.com/cb",  # pragma: allowlist secret
            "",
            "/relative/cb",
            # Review of #193: the toolkit stores redirect URIs space-joined and
            # splits them again, so whitespace would smuggle in a second URI.
            "https://good.example.com/cb http://evil.com/cb",
            "https://good.example.com/cb\nhttp://evil.com/cb",
            "https://good.example.com/cb\thttp://evil.com/cb",
            "https://good.example.com/c b",
        ],
    )
    def test_refuses_everything_else(self, uri: str) -> None:
        assert is_allowed_redirect_uri(uri) is False


@pytest.mark.unit
class TestRedirectHost:
    def test_is_what_the_person_can_check_on_the_consent_screen(self) -> None:
        assert redirect_host("https://Claude.ai/api/mcp/auth_callback") == "claude.ai"
        assert redirect_host("http://127.0.0.1:33418/cb") == "127.0.0.1:33418"

    def test_shows_an_internationalized_host_in_punycode(self) -> None:
        # A look-alike Unicode host is shown as what it really is.
        lookalike = "https://cl\u0430ude.ai/cb"  # a Cyrillic small a (U+0430)
        assert redirect_host(lookalike) == "xn--clude-5ve.ai"
        assert redirect_host("https://bücher.example:8443/cb") == "xn--bcher-kva.example:8443"


@pytest.mark.unit
class TestConnectionLabel:
    def test_is_the_client_name_trimmed(self) -> None:
        assert connection_label("  Claude  ") == "Claude"

    def test_cuts_a_long_name_to_the_label_limit(self) -> None:
        assert connection_label("x" * 60) == "x" * 40

    @pytest.mark.parametrize("name", ["", "   ", "evil‮name", "line\nbreak"])
    def test_falls_back_when_the_name_is_blank_or_unsafe(self, name: str) -> None:
        # The name comes from an anonymous registration (D17).
        assert connection_label(name) == FALLBACK_CLIENT_NAME == "OAuth client"


@pytest.mark.unit
class TestWithIssuer:
    def test_adds_iss_to_the_redirect(self) -> None:
        # RFC 9207: also on errors (access_denied), which the toolkit skips.
        assert with_issuer(
            "https://client.example.com/cb?error=access_denied&state=s1",
            "https://kanban.example.com",
        ) == (
            "https://client.example.com/cb?error=access_denied&state=s1"
            "&iss=https%3A%2F%2Fkanban.example.com"
        )

    def test_replaces_an_iss_already_there(self) -> None:
        assert with_issuer("https://c.example.com/cb?iss=x&code=1", "https://k.example.com") == (
            "https://c.example.com/cb?code=1&iss=https%3A%2F%2Fk.example.com"
        )


BASE = "https://kanban.example.com"
GOOD: dict[str, Any] = {
    "state": "s1",
    "redirect_uri": "https://client.example.com/cb",
    "resources": [],
}


@pytest.mark.unit
class TestAuthorizationRequestProblem:
    def test_a_sound_request_has_none(self) -> None:
        assert authorization_request_problem(**GOOD, base_url=BASE) is None
        with_mcp = {**GOOD, "resources": [f"{BASE}/mcp"]}
        assert authorization_request_problem(**with_mcp, base_url=BASE) is None

    @pytest.mark.parametrize(
        ("change", "problem"),
        [
            ({"state": ""}, "The request has no state parameter."),
            ({"state": "   "}, "The request has no state parameter."),
            ({"redirect_uri": "http://client.example.com/cb"}, "The redirect URI must be https"),
            ({"redirect_uri": ""}, "The redirect URI must be https"),
            ({"resources": ["https://other.example.com/api"]}, "This server only grants access"),
            ({"code_challenge_method": "plain"}, "The request must use PKCE"),
            ({"code_challenge_method": ""}, "The request must use PKCE"),
        ],
    )
    def test_names_what_is_wrong(self, change: dict[str, Any], problem: str) -> None:
        found = authorization_request_problem(**{**GOOD, **change}, base_url=BASE)

        assert found is not None and found.startswith(problem)
