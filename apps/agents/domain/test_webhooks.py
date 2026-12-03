import pytest

from apps.agents.domain.exceptions import (
    InvalidWebhookAuthorization,
    InvalidWebhookUrl,
    WebhookHostNotAllowed,
)
from apps.agents.domain.webhooks import (
    MAX_WEBHOOK_AUTHORIZATION_LENGTH,
    MAX_WEBHOOK_URL_LENGTH,
    SECRET_SCHEME,
    WebhookTarget,
    issue_webhook_secret,
    normalize_webhook_authorization,
    normalize_webhook_url,
    pick_public_address,
    secret_prefix,
    webhook_settings_change,
    webhook_target,
)

# One message for every refusal: it states the whole rule and never quotes
# the value (it is a credential).
AUTHORIZATION_RULE = "Use printable ASCII only, up to 1000 characters, no line breaks."

# Hosts that reach kanban.ia's own machine or network. Each one was either
# saved and delivered (loopback) or saved and attempted (metadata, private)
# before the SSRF fix.
NON_PUBLIC_ADDRESSES = [
    "127.0.0.1",
    "127.1.2.3",
    "0.0.0.0",
    "10.0.0.1",
    "172.16.0.1",
    "192.168.1.10",
    "169.254.169.254",
    "100.64.0.1",
    "224.0.0.1",
    "::1",
    "::",
    "fe80::1",
    "fc00::1",
    "::ffff:127.0.0.1",
    "::ffff:169.254.169.254",
]


@pytest.mark.unit
class TestNormalizeWebhookUrl:
    @pytest.mark.parametrize(
        "raw",
        [
            "https://agent.example.com/hooks/kanban",
            "http://agent.example.com:8765/",
            "https://agent.example.com:8443/hook?team=red",
            "https://93.184.215.14/hook",
            "https://[2606:2800:21f:cb07:6820:80da:af6b:8b2c]/hook",
        ],
    )
    def test_accepts_http_and_https_urls(self, raw: str) -> None:
        assert normalize_webhook_url(raw) == raw

    def test_strips_surrounding_whitespace(self) -> None:
        assert normalize_webhook_url("  https://a.example/h  ") == "https://a.example/h"

    def test_blank_means_no_webhook(self) -> None:
        assert normalize_webhook_url("   ") == ""

    @pytest.mark.parametrize(
        "raw",
        ["ftp://a.example/h", "a.example/h", "https://", "javascript:alert(1)", "https:///path"],
    )
    def test_rejects_anything_but_an_absolute_http_url(self, raw: str) -> None:
        with pytest.raises(InvalidWebhookUrl, match="http:// or https://"):
            normalize_webhook_url(raw)

    def test_rejects_credentials_in_the_url(self) -> None:
        # The pragma: a made-up credential, the input this rule must refuse.
        url = "https://user:pass@a.example/h"  # pragma: allowlist secret
        with pytest.raises(InvalidWebhookUrl, match="credentials"):
            normalize_webhook_url(url)

    def test_rejects_an_oversized_url(self) -> None:
        raw = "https://a.example/" + "x" * MAX_WEBHOOK_URL_LENGTH
        with pytest.raises(InvalidWebhookUrl, match=str(MAX_WEBHOOK_URL_LENGTH)):
            normalize_webhook_url(raw)

    def test_rejects_an_invalid_port(self) -> None:
        with pytest.raises(InvalidWebhookUrl, match="port"):
            normalize_webhook_url("https://a.example:99999/h")

    # urlsplit itself raises ValueError on these: an unclosed IPv6 bracket,
    # and a host that NFKC-normalizes into a URL delimiter.
    @pytest.mark.parametrize(
        "raw", ["https://[", "http://[::1/h", "https://a\N{FULLWIDTH NUMBER SIGN}b.example/"]
    )
    def test_rejects_a_url_that_cannot_be_parsed(self, raw: str) -> None:
        with pytest.raises(InvalidWebhookUrl, match="cannot be read") as caught:
            normalize_webhook_url(raw)
        assert raw not in str(caught.value)

    @pytest.mark.parametrize("address", NON_PUBLIC_ADDRESSES)
    def test_rejects_a_non_public_ip_literal(self, address: str) -> None:
        host = f"[{address}]" if ":" in address else address
        with pytest.raises(WebhookHostNotAllowed, match="public host"):
            normalize_webhook_url(f"http://{host}:8765/hook")

    @pytest.mark.parametrize(
        "host", ["localhost", "LOCALHOST", "localhost.", "agent.localhost", "printer.local"]
    )
    def test_rejects_local_only_names(self, host: str) -> None:
        with pytest.raises(WebhookHostNotAllowed):
            normalize_webhook_url(f"http://{host}:8765/hook")

    @pytest.mark.parametrize(
        "raw", ["http://localhost:8765/", "http://127.0.0.1:8765/", "http://10.0.0.1/h"]
    )
    def test_the_dev_escape_accepts_local_hosts(self, raw: str) -> None:
        assert normalize_webhook_url(raw, allow_private_hosts=True) == raw


@pytest.mark.unit
class TestWebhookTarget:
    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("https://a.example/h", WebhookTarget("a.example", 443)),
            ("http://a.example/h", WebhookTarget("a.example", 80)),
            ("https://A.Example:8443/h", WebhookTarget("a.example", 8443)),
            ("https://[2606:2800::1]/h", WebhookTarget("2606:2800::1", 443)),
        ],
    )
    def test_names_the_host_and_port_to_resolve(self, url: str, expected: WebhookTarget) -> None:
        assert webhook_target(url) == expected


@pytest.mark.unit
class TestPickPublicAddress:
    def test_returns_the_first_address_when_all_are_public(self) -> None:
        assert pick_public_address(["93.184.215.14", "2606:2800::1"]) == "93.184.215.14"

    @pytest.mark.parametrize("address", NON_PUBLIC_ADDRESSES)
    def test_rejects_a_non_public_address(self, address: str) -> None:
        with pytest.raises(WebhookHostNotAllowed):
            pick_public_address([address])

    def test_rejects_when_any_address_is_not_public(self) -> None:
        # A name with one public and one private record could be answered
        # with the private one by the resolver the sender uses.
        with pytest.raises(WebhookHostNotAllowed):
            pick_public_address(["93.184.215.14", "127.0.0.1"])

    def test_rejects_no_addresses(self) -> None:
        with pytest.raises(WebhookHostNotAllowed):
            pick_public_address([])

    def test_the_dev_escape_returns_a_private_address(self) -> None:
        assert pick_public_address(["127.0.0.1"], allow_private_hosts=True) == "127.0.0.1"


@pytest.mark.unit
class TestWebhookSecret:
    def test_issues_a_recognizable_secret_from_the_given_randomness(self) -> None:
        assert issue_webhook_secret("abc123") == SECRET_SCHEME + "abc123"

    def test_prefix_is_the_scheme_and_six_characters(self) -> None:
        assert secret_prefix("whsec_abcdefghijkl") == "whsec_abcdef"


@pytest.mark.unit
class TestNormalizeWebhookAuthorization:
    def test_keeps_the_value_as_pasted_without_surrounding_whitespace(self) -> None:
        assert normalize_webhook_authorization("  Bearer abc.DEF-123  ") == "Bearer abc.DEF-123"

    def test_blank_means_no_header(self) -> None:
        assert normalize_webhook_authorization(" \t ") == ""

    def test_accepts_the_longest_allowed_value(self) -> None:
        value = "Bearer " + "a" * (MAX_WEBHOOK_AUTHORIZATION_LENGTH - 7)

        assert normalize_webhook_authorization(value) == value

    def test_rejects_an_oversized_value(self) -> None:
        with pytest.raises(InvalidWebhookAuthorization) as caught:
            normalize_webhook_authorization("a" * (MAX_WEBHOOK_AUTHORIZATION_LENGTH + 1))

        assert str(caught.value) == AUTHORIZATION_RULE

    # A line break would let the value inject headers of its own; any other
    # control or non-ASCII character is refused by the HTTP client at send
    # time, with the value quoted in the error.
    @pytest.mark.parametrize(
        "raw", ["Bearer a\r\nX-Evil: 1", "Bearer a\nb", "Bearer a\x00b", "Bearer a\tb", "Bearer é"]
    )
    def test_rejects_control_and_non_ascii_characters(self, raw: str) -> None:
        with pytest.raises(InvalidWebhookAuthorization) as caught:
            normalize_webhook_authorization(raw)

        assert str(caught.value) == AUTHORIZATION_RULE


@pytest.mark.unit
class TestWebhookSettingsChange:
    def test_a_save_that_changes_nothing_is_none(self) -> None:
        assert (
            webhook_settings_change(
                "https://a/h", "https://a/h", "Bearer x", "Bearer x", secret_issued=False
            )
            is None
        )

    def test_says_whether_each_is_set_and_changed_never_the_values(self) -> None:
        change = webhook_settings_change("", "https://a/h?k=v", "", "Bearer x", secret_issued=True)

        assert change == {
            "has_url": True,
            "url_changed": True,
            "has_authorization": True,
            "authorization_changed": True,
            "secret_issued": True,
        }

    def test_only_the_authorization_removed(self) -> None:
        change = webhook_settings_change(
            "https://a/h", "https://a/h", "Bearer x", "", secret_issued=False
        )

        assert change == {
            "has_url": True,
            "url_changed": False,
            "has_authorization": False,
            "authorization_changed": True,
            "secret_issued": False,
        }

    def test_a_secret_issued_alone_is_a_change(self) -> None:
        change = webhook_settings_change("https://a/h", "https://a/h", "", "", secret_issued=True)

        assert change is not None
        assert change["secret_issued"] is True
