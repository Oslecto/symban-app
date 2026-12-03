import ipaddress
from collections.abc import Callable, Generator, Iterator
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, override_settings
from playwright.sync_api import Page, expect

from apps.accounts._resend_helpers import API_KEY, FakeResend, serving
from apps.accounts.gateways import resend_backend
from apps.agents.domain.exceptions import WebhookHostUnresolvable
from apps.agents.domain.webhooks import WebhookTarget
from apps.agents.gateways import webhook_host_gateway

# A public address (TEST-NET would be refused: it is not globally routable).
PUBLIC_ADDRESS = "93.184.215.14"


@pytest.fixture
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, list[str]]]:
    """Replace DNS at the gateway (CLAUDE.md, "Mock policy": the resolver is
    external and unstable). Unknown hosts resolve to PUBLIC_ADDRESS; a test
    sets `fake_dns[host] = [...]` to point a name elsewhere, or to `[]` to
    make it unresolvable. IP literals resolve to themselves, like getaddrinfo."""
    records: dict[str, list[str]] = {}

    def resolve(target: WebhookTarget) -> list[str]:
        try:
            return [str(ipaddress.ip_address(target.host))]
        except ValueError:
            pass  # A name: look it up in the records below.
        addresses = records.get(target.host, [PUBLIC_ADDRESS])
        if not addresses:
            raise WebhookHostUnresolvable()
        return addresses

    monkeypatch.setattr(webhook_host_gateway, "resolve", resolve)
    yield records


@pytest.fixture(autouse=True)
def attachments_storage(tmp_path: Path) -> Iterator[Path]:
    """Attachments (K85) go to a fresh temporary folder in every test, never
    to the developer's .attachments/ nor to a bucket: no network. Changing
    STORAGES resets Django's storage handler. Yields the folder."""
    folder = tmp_path / "attachments"
    storage = {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(folder)},
    }
    with override_settings(STORAGES={**settings.STORAGES, "attachments": storage}):
        yield folder


@pytest.fixture
def fake_resend(settings: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeResend]:
    """The `default` mailer is the real Resend backend, pointed at a local
    stand-in for the API with a short timeout: nothing leaves the machine.
    Shared by the password reset (K117) and invitation (K141.2) tests."""
    with serving() as fake:
        monkeypatch.setattr(resend_backend, "API_URL", fake.url)
        settings.MAILERS = {
            "default": {
                "BACKEND": "apps.accounts.gateways.resend_backend.EmailBackend",
                "OPTIONS": {"api_key": API_KEY, "timeout": 0.5},
            }
        }
        yield fake


# The browser (e2e) tests (K278): Playwright drives Chromium against
# pytest-django's live_server. Each e2e test runs at a phone width
# (CLAUDE.md, "Mobile-first": every screen works at 360px); one marked
# `both_widths` also at a desktop width, only when it asserts layout that
# changes with the width (K367: the second run of the rest proved nothing
# new and doubled the e2e time).
PHONE = {"360px": 360}
E2E_VIEWPORTS = {**PHONE, "1280px": 1280}


def _parametrizes(metafunc: pytest.Metafunc, name: str) -> bool:
    for mark in metafunc.definition.iter_markers("parametrize"):
        names = mark.args[0]
        if name in (names.split(",") if isinstance(names, str) else names):
            return True
    return False


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """The widths of an e2e test: 360px, plus 1280px with `both_widths`. A
    test that parametrizes browser_context_args itself keeps its widths."""
    name = "browser_context_args"
    if name not in metafunc.fixturenames or _parametrizes(metafunc, name):
        return
    both = metafunc.definition.get_closest_marker("both_widths") is not None
    widths = E2E_VIEWPORTS if both else PHONE
    metafunc.parametrize(name, list(widths.values()), ids=list(widths), indirect=True)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(
    item: pytest.Item, nextitem: pytest.Item | None
) -> Generator[None, object, object]:
    """Playwright's sync API keeps an event loop on the test's thread, and
    Django refuses ORM calls from a thread with a running loop. The test
    thread only awaits the browser and the live server answers on its own
    thread, so the check is a false alarm in an e2e test: off from its
    setup (the session's test database included) to its teardown, and back
    on for any other test of a mixed run."""
    if item.get_closest_marker("e2e") is None:
        return (yield)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DJANGO_ALLOW_ASYNC_UNSAFE", "true")
        return (yield)


@pytest.fixture
def browser_context_args(
    browser_context_args: dict[str, Any],
    live_server: Any,
    request: pytest.FixtureRequest,
) -> dict[str, Any]:
    """pytest-playwright's context options, per test: the live server as the
    base URL (page.goto("/login/")) and the viewport of this run. Any: the
    plugin's options dict and pytest-django's LiveServer."""
    return {
        **browser_context_args,
        "base_url": live_server.url,
        "viewport": {"width": request.param, "height": 800},
    }


# The ceiling for every wait of an e2e test, page actions and expect()
# alike (Playwright's defaults: 30 s and 5 s). The live server shares the
# CPU with the browser and with any suite running beside it (other xdist
# workers, other worktrees); starved like that it took up to 9.4 s to
# answer a local request, and the 5 s expect() failed on a correct page
# (K278.1). The waits still wait on page state, never on time, so a
# raised ceiling hides no race: the drag race is still caught by the test
# that delays the move (K278.1 PR, "How I proved it").
E2E_TIMEOUT_MS = 15_000


@pytest.fixture
def page(page: Page) -> Iterator[Page]:
    """pytest-playwright's page, with E2E_TIMEOUT_MS for its actions and
    for expect(). At the end it waits for every answer and leaves for a
    blank page, so no request of the live server is still in a
    transaction when pytest-django empties the tables (a TRUNCATE beside a
    running request deadlocked, and the next test met the old rows).

    An uncaught JS error on the page fails the test at teardown: a
    TypeError in quote.js went unseen while its e2e tests stayed green
    (K393, K396)."""
    page_errors: list[str] = []
    page.on("pageerror", lambda error: page_errors.append(error.stack or str(error)))
    page.set_default_timeout(E2E_TIMEOUT_MS)
    expect.set_options(timeout=E2E_TIMEOUT_MS)
    yield page
    page.wait_for_load_state("networkidle")
    page.goto("about:blank")
    if page_errors:
        pytest.fail(
            "Uncaught JS error(s) on the page; fix the script, not the test:\n"
            + "\n\n".join(page_errors),
            pytrace=False,
        )


@pytest.fixture
def sign_in(page: Page, live_server: Any) -> Callable[[User], None]:
    """Signs a user in for the browser: a session made by Django's test
    client, its cookie handed to the page. The login form itself is the
    server's, covered by the view tests (apps/accounts/test_views.py). Any: pytest-django's
    LiveServer."""

    def sign_in(user: User) -> None:
        client = Client()
        client.force_login(user)
        cookie = client.cookies[settings.SESSION_COOKIE_NAME]
        page.context.add_cookies(
            [{"name": cookie.key, "value": cookie.value, "url": live_server.url}]
        )

    return sign_in
