"""The activation and reactivation emails (K322), rendered from
templates/lifecycle/email. Sending is apps.accounts' email_gateway."""

from django.conf import settings
from django.template.loader import render_to_string
from django.urls import reverse

from apps.accounts.domain.emails import OutgoingEmail
from apps.lifecycle.domain.emails import EmailKind

TEMPLATES = "lifecycle/email"
# Where each email's button leads. Activation: the guided start (K320),
# whose steps connect the first agent. Reactivation: the person's boards.
_DESTINATIONS = {
    EmailKind.ACTIVATION: "boards:welcome",
    EmailKind.REACTIVATION: "core:my_boards",
}


def unsubscribe_link(token: str) -> str:
    return f"{settings.PUBLIC_BASE_URL}{reverse('lifecycle:unsubscribe', args=[token])}"


def unsubscribe_headers(link: str) -> dict[str, str]:
    """RFC 2369's List-Unsubscribe and RFC 8058's one-click POST: the mail
    client shows its own Unsubscribe button, which POSTs to `link`."""
    return {
        "List-Unsubscribe": f"<{link}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }


def lifecycle_email(kind: EmailKind, to: str, unsubscribe: str) -> OutgoingEmail:
    """The `kind` email to `to`, its footer linking to `unsubscribe`. Links
    are built from PUBLIC_BASE_URL, never a request's Host (there is no
    request: a job sends it)."""
    context = {
        "link": f"{settings.PUBLIC_BASE_URL}{reverse(_DESTINATIONS[kind])}",
        "unsubscribe_link": unsubscribe,
    }
    # A header cannot hold a line break; the template ends with one.
    subject = "".join(render_to_string(f"{TEMPLATES}/{kind}_subject.txt").splitlines())
    return OutgoingEmail(
        to=to,
        subject=subject,
        text=render_to_string(f"{TEMPLATES}/{kind}_email.txt", context),
        html=render_to_string(f"{TEMPLATES}/{kind}_email.html", context),
    )
