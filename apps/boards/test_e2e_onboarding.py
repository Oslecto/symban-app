"""The onboarding to the first card, in a real browser (K320.4): a new
person signs up, connects their AI and watches it build the board and work
its first card; someone who makes the board by hand gets the "finish
setting up" banner until an agent writes. The agent is an MCP client over
HTTP with the OAuth connection's token, as Claude would be."""

import re
from collections.abc import Iterator
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.core import mail
from playwright.sync_api import Page, Route, expect

from apps.conftest import E2E_TIMEOUT_MS
from apps.integrations.gateways import captcha_gateway
from apps.mcp.test_e2e_agent import LIVE_TIMEOUT_MS, McpClient
from apps.oauth.factories import access_token, oauth_connection
from apps.workspaces._accept_helpers import a_user, own_workspace
from apps.workspaces._signup_helpers import EMAIL, PASSWORD, open_signup_settings
from apps.workspaces.models import Membership

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

CARD = "Try the board"

# Cloudflare's widget script, replaced in the browser: it fills the field the
# real widget fills, without the network. Its server-side check is faked at
# the gateway below (CLAUDE.md, "Mock policy": a third party).
FAKE_TURNSTILE = """
document.querySelectorAll(".cf-turnstile").forEach((widget) => {
  const field = document.createElement("input");
  field.type = "hidden";
  field.name = widget.dataset.responseFieldName;
  field.value = "e2e-token";
  widget.appendChild(field);
});
"""


@pytest.fixture(autouse=True)
def _signup_on(settings: Any) -> Iterator[None]:
    """Sign-up open with its third parties faked, and a public address, so
    the connect step shows it. Any: pytest-django's settings fixture."""
    open_signup_settings(settings)
    with mock.patch.object(captcha_gateway, "verify", autospec=True):
        yield


@pytest.fixture(autouse=True)
def _live_waits(page: Page) -> Iterator[None]:
    """The assistant checks every 5 s and the board every 8 s: expect()
    may wait that long for the page to change, then back."""
    expect.set_options(timeout=LIVE_TIMEOUT_MS)
    yield
    expect.set_options(timeout=E2E_TIMEOUT_MS)


def _fake_turnstile(route: Route) -> None:
    route.fulfill(content_type="text/javascript", body=FAKE_TURNSTILE)


def _emailed_link() -> str:
    [message] = mail.outbox
    match = re.search(r"https?://\S+/signup/[^/\s]+/", str(message.body))
    assert match is not None
    return match.group(0)


def _sign_up(page: Page) -> User:
    """Through the UI: the email step, the emailed link, name and password
    (K278.1; K367: the sign-up e2e test was this first half). Lands on the
    assistant. Signing out and back in are the server's, proved by the view
    tests (apps/accounts/test_views.py)."""
    page.route("https://challenges.cloudflare.com/**", _fake_turnstile)
    page.goto("/signup/")
    page.get_by_label("Email").fill(EMAIL)
    page.get_by_role("button", name="Email me a link").click()
    expect(page.get_by_text(EMAIL)).to_be_visible()
    page.goto(re.sub(r"^https?://[^/]+", "", _emailed_link()))
    page.get_by_label("Your name").fill("Ana")
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Create account").click()
    expect(page).to_have_url(re.compile(r"/boards/welcome/$"))
    return User.objects.get(email=EMAIL)


def _connect(live_server: Any, user: User) -> McpClient:
    """What the person's Approve in their AI app writes (K107.2): the
    workspace's OAuth connection, and the access token the app then holds.
    Any: pytest-django's LiveServer."""
    workspace_id = Membership.objects.get(user=user).workspace_id
    connection = oauth_connection(workspace_id, user.pk)
    return McpClient(live_server, access_token(connection))


def _finish_setup(page: Page) -> Any:
    return page.get_by_role("region", name="Finish setup")


def test_signs_up_connects_and_sees_the_first_card_the_ai_worked(
    page: Page, live_server: Any
) -> None:
    user = _sign_up(page)
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_role("heading", name="Add Symban to Claude")).to_be_visible()
    expect(page.get_by_text("Waiting for Claude")).to_be_visible()

    agent = _connect(live_server, user)
    # The page checks for the connection by itself (every 5 s).
    page.get_by_role("link", name="Continue", exact=True).click()
    expect(page.get_by_role("heading", name="Tell Claude what you do")).to_be_visible()

    # The AI builds the board, as the onboarding guide has it do.
    board = agent.call("create_board", name="Sales", template="prospecting", event_id="e2e-b")[
        "board"
    ]
    helper = agent.call(
        "create_agent", name="Coordinator", color="blue", board_id=board["id"], event_id="e2e-a"
    )["agent"]
    agent.call(
        "update_playbook",
        content="# Sales\n\nOne card per lead.",
        board_id=board["id"],
        event_id="e2e-p",
        as_agent=helper["id"],
    )
    agent.call(
        "create_task",
        title=CARD,
        column_id=board["columns"][0]["id"],
        event_id="e2e-t",
        as_agent=helper["id"],
    )

    # The live list (every 5 s) ticks the last step with the card's link.
    worked = page.get_by_role("listitem").filter(has_text="First card worked")
    first_card = worked.get_by_role("link", name=re.compile(rf"{CARD}$"))
    expect(first_card).to_be_visible()
    expect(page.get_by_role("status").filter(has_text="First card worked: ")).to_have_count(1)

    first_card.click()
    expect(page).to_have_url(re.compile(rf"/b/{board['id']}-[a-z0-9-]+/t/\d+-[a-z0-9-]+/$"))
    expect(page.get_by_role("dialog").get_by_role("heading", name=CARD)).to_be_visible()
    expect(_finish_setup(page)).to_have_count(0)


def test_a_board_made_by_hand_shows_the_banner_until_the_ai_writes(
    page: Page, sign_in: Any, live_server: Any
) -> None:
    user = a_user()
    own_workspace(user)
    sign_in(user)
    page.goto("/boards/welcome/")
    page.get_by_role("link", name="Make a board myself").click()
    page.get_by_role("button", name="Create board").click()
    expect(page).to_have_url(re.compile(r"/b/\d+-[a-z0-9-]+/$"))
    board_url = page.url
    board_id = int(re.findall(r"/b/(\d+)-", board_url)[0])

    expect(_finish_setup(page)).to_be_visible()
    expect(page.get_by_role("link", name="Connect your AI")).to_be_visible()
    # boards/setup_banner.js (deferred) marks the banner once it listens:
    # a click before that does nothing.
    expect(page.locator("#setup-banner")).to_have_attribute("data-seen", "1")
    page.get_by_role("button", name="Hide until next visit").click()
    expect(_finish_setup(page)).to_have_count(0)
    page.reload()
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    expect(_finish_setup(page)).to_have_count(0)

    agent = _connect(live_server, user)
    # A new tab starts a new browser session: the dismissal (sessionStorage)
    # is gone, and the workspace is connected now.
    later = page.context.new_page()
    try:
        later.goto(board_url)
        expect(_finish_setup(later)).to_be_visible()
        expect(later.get_by_role("link", name="Continue setup")).to_be_visible()
        later.evaluate("window.e2eSamePage = true")

        helper = agent.call(
            "create_agent", name="Coordinator", color="blue", board_id=board_id, event_id="e2e-a"
        )["agent"]
        agent.call(
            "create_task",
            title=CARD,
            board_id=board_id,
            column_name="To do",
            event_id="e2e-t",
            as_agent=helper["id"],
        )

        done = later.get_by_role("region", name="Setup")
        expect(done.get_by_text("Your AI wrote its first card.")).to_be_visible()
        expect(done.get_by_role("link", name=re.compile(r"^Open "))).to_be_visible()
        expect(_finish_setup(later)).to_have_count(0)
        # The live poll swapped it: the page was never reloaded.
        assert later.evaluate("window.e2eSamePage") is True
    finally:
        later.wait_for_load_state("networkidle")
        later.close()
