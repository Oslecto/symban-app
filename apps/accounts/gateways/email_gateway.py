"""Outgoing email (K117), through the `default` mailer: Resend's HTTPS API
in production (resend_backend, K127), the console in dev, locmem in the
tests (config/settings/base.py)."""

from datetime import datetime, timedelta

from django.conf import settings
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.accounts.domain.durations import duration_text
from apps.accounts.domain.email_change import EMAIL_CHANGE_LIFETIME
from apps.accounts.domain.emails import OutgoingEmail
from apps.accounts.domain.exceptions import EmailNotConfigured, EmailNotSent, EmailRejected
from apps.accounts.gateways.resend_backend import IDEMPOTENCY_HEADER, ResendError

MAILER = "default"
TEMPLATES = "accounts/email"


def is_configured() -> bool:
    """Whether this deployment can send email. Every email it sends links
    back to the app, and a link built from the request's Host could be
    poisoned, so a mailer without PUBLIC_BASE_URL counts as none."""
    return MAILER in mail.mailers and bool(settings.PUBLIC_BASE_URL)


def send(
    email: OutgoingEmail, *, idempotency_key: str, headers: dict[str, str] | None = None
) -> None:
    """Send `email` from DEFAULT_FROM_EMAIL. Every send with the same
    `idempotency_key` is one email for Resend. `headers` are extra email
    headers (the lifecycle emails' List-Unsubscribe, K322.3); the
    transactional emails send none. Raises EmailNotConfigured;
    EmailNotSent when Resend cannot be reached or fails on its side (worth
    retrying); EmailRejected when it refuses the email."""
    if not is_configured():
        raise EmailNotConfigured()
    message = EmailMultiAlternatives(
        subject=email.subject,
        body=email.text,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[email.to],
        headers={**(headers or {}), IDEMPOTENCY_HEADER: idempotency_key},
    )
    message.attach_alternative(email.html, "text/html")
    try:
        message.send(using=MAILER)
    except ResendError as exc:
        raise (EmailNotSent() if exc.transient else EmailRejected()) from exc


def password_reset_email(to: str, link: str) -> OutgoingEmail:
    """The password reset email (K117) for the account `to`, with its
    set-a-new-password `link` and how long the link lasts
    (PASSWORD_RESET_TIMEOUT)."""
    context = {
        "email": to,
        "link": link,
        "valid_for": duration_text(settings.PASSWORD_RESET_TIMEOUT),
    }
    # A header cannot hold a line break; the template ends with one.
    subject = "".join(render_to_string(f"{TEMPLATES}/password_reset_subject.txt").splitlines())
    return OutgoingEmail(
        to=to,
        subject=subject,
        text=render_to_string(f"{TEMPLATES}/password_reset_email.txt", context),
        html=render_to_string(f"{TEMPLATES}/password_reset_email.html", context),
    )


def email_change_confirmation(to: str, link: str) -> OutgoingEmail:
    """The confirmation email (K156.3) to the new address only, with the
    link that makes it the sign-in email and how long the link lasts."""
    context = {
        "email": to,
        "link": link,
        "valid_for": duration_text(int(EMAIL_CHANGE_LIFETIME.total_seconds())),
    }
    subject = "".join(render_to_string(f"{TEMPLATES}/email_change_subject.txt").splitlines())
    return OutgoingEmail(
        to=to,
        subject=subject,
        text=render_to_string(f"{TEMPLATES}/email_change_email.txt", context),
        html=render_to_string(f"{TEMPLATES}/email_change_email.html", context),
    )


def email_change_notice(to: str, new_email: str) -> OutgoingEmail:
    """The security notice (K156.3) to the previous sign-in address, once
    the change has been confirmed. No link."""
    context = {"new_email": new_email}
    subject = "".join(render_to_string(f"{TEMPLATES}/email_change_notice_subject.txt").splitlines())
    return OutgoingEmail(
        to=to,
        subject=subject,
        text=render_to_string(f"{TEMPLATES}/email_change_notice.txt", context),
        html=render_to_string(f"{TEMPLATES}/email_change_notice.html", context),
    )


def invitation_email(
    to: str, link: str, *, inviter: str, workspace: str, expires_at: datetime
) -> OutgoingEmail:
    """The invitation email (K141.2) to `to`: who invited them, to which
    workspace, the accept `link` and the day it stops working."""
    context = {
        "inviter": inviter,
        "workspace": workspace,
        "link": link,
        "expires_on": timezone.localtime(expires_at),
    }
    subject = "".join(render_to_string(f"{TEMPLATES}/invitation_subject.txt", context).splitlines())
    return OutgoingEmail(
        to=to,
        subject=subject,
        text=render_to_string(f"{TEMPLATES}/invitation_email.txt", context),
        html=render_to_string(f"{TEMPLATES}/invitation_email.html", context),
    )


def signup_email(to: str, link: str, lifetime: timedelta) -> OutgoingEmail:
    """The sign-up email (K166.1) to an address with no account: the `link`
    that proves it, and how long the link lasts."""
    context = {
        "email": to,
        "link": link,
        "valid_for": duration_text(int(lifetime.total_seconds())),
    }
    subject = "".join(render_to_string(f"{TEMPLATES}/signup_subject.txt").splitlines())
    return OutgoingEmail(
        to=to,
        subject=subject,
        text=render_to_string(f"{TEMPLATES}/signup_email.txt", context),
        html=render_to_string(f"{TEMPLATES}/signup_email.html", context),
    )


def signup_account_exists_email(to: str) -> OutgoingEmail:
    """Sent instead of the sign-up link when `to` already has an account
    (K166.1): sign in, or set a new password. No sign-up link, so the page
    that asked never learns which email went out. The host is
    PUBLIC_BASE_URL, never a request's Host."""
    context = {
        "email": to,
        "sign_in_link": f"{settings.PUBLIC_BASE_URL}{reverse('core:login')}",
        "reset_link": f"{settings.PUBLIC_BASE_URL}{reverse('accounts:password_reset')}",
    }
    subject = "".join(
        render_to_string(f"{TEMPLATES}/signup_account_exists_subject.txt").splitlines()
    )
    return OutgoingEmail(
        to=to,
        subject=subject,
        text=render_to_string(f"{TEMPLATES}/signup_account_exists.txt", context),
        html=render_to_string(f"{TEMPLATES}/signup_account_exists.html", context),
    )
