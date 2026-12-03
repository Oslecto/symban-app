import pytest
from django.test import override_settings

from core import spam_check


@pytest.mark.unit
class TestReady:
    @override_settings(
        TURNSTILE_SITE_KEY="site",
        TURNSTILE_SECRET_KEY="secret",  # pragma: allowlist secret
    )
    def test_with_both_keys(self) -> None:
        assert spam_check.ready() is True
        assert spam_check.site_key() == "site"

    @pytest.mark.parametrize(("site", "secret"), [("", "secret"), ("site", ""), ("", "")])
    def test_not_without_either_key(self, site: str, secret: str) -> None:
        with override_settings(TURNSTILE_SITE_KEY=site, TURNSTILE_SECRET_KEY=secret):
            assert spam_check.ready() is False
