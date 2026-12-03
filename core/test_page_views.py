"""K207: `landing_viewed` from the public pages (/, GET /signup/ and, K337,
/software-factory/), with the first-party device cookie. Analytics on with
a key, the send job never runs here: the row in the outbox is what the page
produced."""

from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.analytics.models import OutboxEvent
from apps.workspaces._signup_helpers import open_signup_settings
from core.page_views import DEVICE_COOKIE, DEVICE_COOKIE_MAX_AGE

BROWSER = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Safari/605.1.15"
DEVICE_ID = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"


@pytest.fixture(autouse=True)
def _analytics_and_signup_on(db: None, settings: Any) -> None:
    """Any: pytest-django's settings wrapper is untyped."""
    settings.AMPLITUDE_API_KEY = "amp_test_key_k207"  # pragma: allowlist secret
    open_signup_settings(settings)


def browser(**headers: str) -> Client:
    return Client(headers={"User-Agent": BROWSER, **headers})


def recorded() -> list[dict[str, Any]]:
    """Any: the stored Amplitude payload, JSON."""
    return [row.payload for row in OutboxEvent.objects.order_by("pk")]


@pytest.mark.integration
class TestTracksPageView:
    @pytest.mark.parametrize("path", ["/", "/signup/", "/software-factory/"])
    def test_an_anonymous_view_records_the_event_and_sets_the_cookie(self, path: str) -> None:
        response = browser(Referer="https://www.google.com/search?q=symban").get(
            path, {"utm_source": "google", "utm_medium": "cpc", "q": "x"}
        )

        assert response.status_code == 200
        cookie = response.cookies[DEVICE_COOKIE]
        [event] = recorded()
        assert event["event_type"] == "landing_viewed"
        assert event["device_id"] == cookie.value
        assert event["event_properties"] == {
            "path": path,
            "referrer": "www.google.com",
            "utm_source": "google",
            "utm_medium": "cpc",
        }
        assert "user_id" not in event
        assert (cookie["httponly"], cookie["samesite"], cookie["max-age"]) == (
            True,
            "Lax",
            DEVICE_COOKIE_MAX_AGE,
        )

    def test_the_cookie_is_secure_where_the_session_cookie_is(self, settings: Any) -> None:
        settings.SESSION_COOKIE_SECURE = True

        response = browser().get("/")

        assert response.cookies[DEVICE_COOKIE]["secure"] is True

    def test_a_returning_visitor_keeps_their_device_id(self) -> None:
        client = browser()
        client.cookies[DEVICE_COOKIE] = DEVICE_ID

        client.get("/")
        client.get("/signup/")

        assert [(e["device_id"], e["event_properties"]["path"]) for e in recorded()] == [
            (DEVICE_ID, "/"),
            (DEVICE_ID, "/signup/"),
        ]

    def test_another_spelling_of_the_device_id_is_sent_and_reissued_canonical(self) -> None:
        client = browser()
        client.cookies[DEVICE_COOKIE] = f"{{{DEVICE_ID.upper()}}}"

        response = client.get("/")

        [event] = recorded()
        assert (event["device_id"], response.cookies[DEVICE_COOKIE].value) == (DEVICE_ID, DEVICE_ID)

    @pytest.mark.parametrize(
        "headers",
        [
            {"Sec-GPC": "1"},
            {"DNT": "1"},
            {"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1)"},
            {"User-Agent": ""},
            {"Sec-Purpose": "prefetch"},
        ],
        ids=["gpc", "dnt", "bot", "no-agent", "prefetch"],
    )
    def test_an_opt_out_a_bot_or_a_prefetch_records_nothing_and_sets_no_cookie(
        self, headers: dict[str, str]
    ) -> None:
        response = browser(**headers).get("/")

        assert response.status_code == 200
        assert DEVICE_COOKIE not in response.cookies
        assert recorded() == []

    def test_a_signed_in_person_records_nothing(self) -> None:
        client = browser()
        client.force_login(User.objects.create_user(username="ana", email="ana@example.com"))

        response = client.get("/")

        assert response.status_code == 200
        assert DEVICE_COOKIE not in response.cookies
        assert recorded() == []

    def test_posting_the_signup_form_records_nothing(self) -> None:
        response = browser().post("/signup/", {"email": "ana@example.com"})

        assert response.status_code == 200
        assert DEVICE_COOKIE not in response.cookies
        assert recorded() == []

    def test_a_closed_signup_records_nothing(self, settings: Any) -> None:
        settings.SIGNUP_ENABLED = False

        response = browser().get("/signup/")

        assert response.status_code == 404
        assert recorded() == []

    def test_the_login_page_is_not_tracked(self) -> None:
        response = browser().get("/login/")

        assert response.status_code == 200
        assert recorded() == []
