from dataclasses import replace
from typing import Any

import pytest

from apps.analytics.domain.page_views import (
    PageVisit,
    device_id_from,
    is_bot,
    is_trackable,
    page_view_properties,
    referrer_host,
    utm_properties,
)

BROWSER = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Safari/605.1.15"


# Any: each test changes fields of different types.
def a_visit(**changes: Any) -> PageVisit:
    """An anonymous browser on the landing, with `changes` applied."""
    return replace(PageVisit(path="/", signed_in=False, user_agent=BROWSER), **changes)


@pytest.mark.unit
class TestIsBot:
    @pytest.mark.parametrize(
        "user_agent",
        [
            "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
            "Mozilla/5.0 (compatible; bingbot/2.0)",
            "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php) Crawler",
            "Mozilla/5.0 (compatible; Yahoo! Slurp)",
            "Baiduspider/2.0",
            "Slack-LinkExpanding 1.0 (+https://api.slack.com/robots) Preview",
            "Mozilla/5.0 HeadlessChrome/120.0",
            "curl/8.4.0",
            "Wget/1.21",
            "python-requests/2.31",
            "Go-http-client/2.0",
            "UptimeRobot/2.0; Monitor",
            "",
            "   ",
        ],
    )
    def test_bots_and_blank_agents_are_bots(self, user_agent: str) -> None:
        assert is_bot(user_agent) is True

    def test_a_browser_is_not_a_bot(self) -> None:
        assert is_bot(BROWSER) is False


@pytest.mark.unit
class TestIsTrackable:
    def test_an_anonymous_browser_is_tracked(self) -> None:
        assert is_trackable(a_visit()) is True

    @pytest.mark.parametrize(
        "changes",
        [
            {"signed_in": True},
            {"gpc": "1"},
            {"dnt": "1"},
            {"user_agent": "Googlebot/2.1"},
            {"user_agent": ""},
            {"purpose": "prefetch"},
            {"purpose": "prefetch;prerender"},
        ],
        ids=["signed-in", "gpc", "dnt", "bot", "no-agent", "prefetch", "prerender"],
    )
    def test_is_not_tracked(self, changes: dict[str, Any]) -> None:
        assert is_trackable(a_visit(**changes)) is False

    def test_gpc_or_dnt_zero_is_not_an_opt_out(self) -> None:
        assert is_trackable(a_visit(gpc="0", dnt="0")) is True


@pytest.mark.unit
class TestReferrerHost:
    def test_keeps_only_the_host(self) -> None:
        assert referrer_host("https://News.Ycombinator.com:443/item?id=1#top") == (
            "news.ycombinator.com"
        )

    @pytest.mark.parametrize("referer", ["", "not a url", "android-app://"])
    def test_none_without_a_host(self, referer: str) -> None:
        assert referrer_host(referer) is None


@pytest.mark.unit
class TestUtmProperties:
    def test_keeps_the_three_utm_and_drops_everything_else(self) -> None:
        query = {
            "utm_source": "newsletter",
            "utm_medium": "email",
            "utm_campaign": "launch",
            "utm_term": "kanban",
            "email": "a@b.c",
        }

        assert utm_properties(query) == {
            "utm_source": "newsletter",
            "utm_medium": "email",
            "utm_campaign": "launch",
        }

    def test_drops_blank_values_and_cuts_long_ones(self) -> None:
        query = {"utm_source": "  ", "utm_campaign": " " + "x" * 150}

        assert utm_properties(query) == {"utm_campaign": "x" * 100}


@pytest.mark.unit
class TestPageViewProperties:
    def test_path_referrer_host_and_utm(self) -> None:
        visit = a_visit(
            path="/signup/",
            referer="https://www.linkedin.com/feed/",
            query={"utm_source": "linkedin", "next": "/boards/"},
        )

        assert page_view_properties(visit) == {
            "path": "/signup/",
            "referrer": "www.linkedin.com",
            "utm_source": "linkedin",
        }

    def test_only_the_path_when_nothing_else_came(self) -> None:
        assert page_view_properties(a_visit()) == {"path": "/"}


@pytest.mark.unit
class TestDeviceIdFrom:
    @pytest.mark.parametrize(
        "cookie",
        [
            "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a",
            "urn:uuid:0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a",
            "{0B6C1C0E-6D0C-4A8F-9A59-0F2F7D1C2B3A}",
            "0b6c1c0e6d0c4a8f9a590f2f7d1c2b3a",
        ],
        ids=["canonical", "urn", "braces upper case", "no dashes"],
    )
    def test_a_uuid_comes_back_canonical(self, cookie: str) -> None:
        assert device_id_from(cookie) == "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"

    @pytest.mark.parametrize("cookie", [None, "", "abc", "x" * 36, "<script>"])
    def test_anything_else_is_none(self, cookie: str | None) -> None:
        assert device_id_from(cookie) is None
