import pytest

from apps.agents.domain.exceptions import InvalidWebhookUrl
from apps.dispatches.domain.workspace_webhooks import require_https_url


@pytest.mark.unit
class TestRequireHttpsUrl:
    def test_returns_the_url_stripped(self) -> None:
        assert require_https_url("  https://manager.example/hook ") == (
            "https://manager.example/hook"
        )

    @pytest.mark.parametrize(
        "raw", ["http://manager.example/hook", "HTTPS://manager.example/hook", "ftp://x", "x"]
    )
    def test_refuses_anything_but_https(self, raw: str) -> None:
        # Upper-case passes urlsplit but not the DB's startswith("https://").
        with pytest.raises(
            InvalidWebhookUrl, match=r"^Workspace webhook URL must start with https://\.$"
        ):
            require_https_url(raw)

    @pytest.mark.parametrize("raw", ["", "   "])
    def test_refuses_a_blank_url(self, raw: str) -> None:
        with pytest.raises(InvalidWebhookUrl, match=r"^Enter the workspace webhook URL"):
            require_https_url(raw)
