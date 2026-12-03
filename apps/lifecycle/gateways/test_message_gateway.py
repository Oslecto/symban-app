from pathlib import Path
from typing import Any

import pytest

from apps.lifecycle.domain.emails import GROWTH_MARKER, EmailKind, has_placeholder
from apps.lifecycle.gateways import message_gateway

pytestmark = pytest.mark.integration

UNSUBSCRIBE = "https://symban.example/email/unsubscribe/tok/"
TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates" / "lifecycle" / "email"


@pytest.fixture(autouse=True)
def public_base_url(settings: Any) -> None:
    """Any: pytest-django's settings wrapper is untyped."""
    settings.PUBLIC_BASE_URL = "https://symban.example"


@pytest.mark.parametrize(
    ("kind", "link"),
    [
        (EmailKind.ACTIVATION, "https://symban.example/boards/welcome/"),
        (EmailKind.REACTIVATION, "https://symban.example/boards/"),
    ],
)
def test_links_each_email_to_its_step(kind: EmailKind, link: str) -> None:
    email = message_gateway.lifecycle_email(kind, "ana@example.com", UNSUBSCRIBE)

    assert email.to == "ana@example.com"
    assert link in email.text
    assert f'href="{link}"' in email.html


def test_no_template_holds_a_growth_placeholder() -> None:
    # K335: Growth's texts, approved by the owner (K322, comments 16352 and
    # 16361), replace every placeholder; one left behind blocks sending.
    templates = sorted(TEMPLATE_DIR.iterdir())

    assert [t.name for t in templates if GROWTH_MARKER in t.read_text()] == []
    assert len(templates) == 7


@pytest.mark.parametrize("kind", list(EmailKind))
def test_rendered_emails_have_no_placeholder(kind: EmailKind) -> None:
    email = message_gateway.lifecycle_email(kind, "ana@example.com", UNSUBSCRIBE)

    assert not has_placeholder(email.subject, email.text, email.html)
    assert "\n" not in email.subject


ACTIVATION_BODY = (
    "Symban is a board you share with your AI agents. To get started, connect an "
    "agent over MCP, then tell it: Help me set up my process in Symban. It will ask "
    "a few questions and, once you confirm, set up the board and write the first card."
)
REACTIVATION_BODY = (
    "It's been a few days since anyone wrote on a card in your workspace. Open the "
    "board and give an agent the next task. That's how the work keeps moving."
)
FOOTER = (
    "You're getting this because you have a Symban account. We only send this kind "
    "of note when a workspace looks inactive. Unsubscribing stops these reminders; "
    "password resets, invitations, and signup emails will still arrive."
)
# subject, headline, body, button label, button link (K322, comment 16352).
APPROVED = {
    EmailKind.ACTIVATION: (
        "Connect an agent to start using Symban",
        "Connect your first agent",
        ACTIVATION_BODY,
        "Connect your first agent",
        "https://symban.example/boards/welcome/",
    ),
    EmailKind.REACTIVATION: (
        "Your Symban board has been quiet",
        "Your board has been quiet",
        REACTIVATION_BODY,
        "Open your board",
        "https://symban.example/boards/",
    ),
}


@pytest.mark.parametrize("kind", list(EmailKind))
def test_text_email_has_the_approved_copy(kind: EmailKind) -> None:
    subject, headline, body, button, link = APPROVED[kind]

    email = message_gateway.lifecycle_email(kind, "ana@example.com", UNSUBSCRIBE)

    assert email.subject == subject
    assert email.text.splitlines()[:8] == [headline, "", body, "", f"{button}:", link, "", "--"]
    assert f"{FOOTER}\nUnsubscribe: {UNSUBSCRIBE}\n" in email.text


@pytest.mark.parametrize("kind", list(EmailKind))
def test_html_email_has_the_approved_copy(kind: EmailKind) -> None:
    subject, headline, body, button, link = APPROVED[kind]

    email = message_gateway.lifecycle_email(kind, "ana@example.com", UNSUBSCRIBE)

    assert f"<title>{subject}</title>" in email.html
    assert f'font-weight:600;">{headline}</h1>' in email.html
    assert f'color:#52525b;">{body}</p>' in email.html
    assert f'border-radius:6px;">{button}</a>' in email.html
    assert f'href="{link}"' in email.html
    assert f'{FOOTER} <a href="{UNSUBSCRIBE}"' in email.html
    # Literal template text, not escaped: no entity in place of the copy's
    # apostrophes, and nothing escaped twice.
    assert "&#x27;" not in email.html
    assert "&amp;" not in email.html


@pytest.mark.parametrize("kind", list(EmailKind))
def test_every_email_has_the_unsubscribe_link_in_its_footer(kind: EmailKind) -> None:
    email = message_gateway.lifecycle_email(kind, "ana@example.com", UNSUBSCRIBE)

    assert UNSUBSCRIBE in email.text
    assert f'href="{UNSUBSCRIBE}"' in email.html
    assert ">Unsubscribe</a>" in email.html


def test_unsubscribe_link_is_on_the_public_host() -> None:
    link = message_gateway.unsubscribe_link("a:b")

    assert link == "https://symban.example/email/unsubscribe/a:b/"


def test_unsubscribe_headers_offer_one_click() -> None:
    # RFC 2369 and RFC 8058: the mail client's own Unsubscribe button.
    assert message_gateway.unsubscribe_headers(UNSUBSCRIBE) == {
        "List-Unsubscribe": f"<{UNSUBSCRIBE}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
