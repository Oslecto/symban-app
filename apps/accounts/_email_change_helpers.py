"""Builders for the email-change tests (K156.3)."""

from django.contrib.auth.models import User
from django.core.mail import EmailMessage

from apps.workspaces.factories import UserFactory

PASSWORD = "correct-horse"  # pragma: allowlist secret (a test fixture)


def a_person(email: str = "ana@example.com", password: str = PASSWORD) -> User:
    person = UserFactory.create(email=email, first_name="Ana", last_name="Lima")
    person.set_password(password)
    person.save()
    return person


def token_in(message: EmailMessage) -> str:
    """The token of the confirmation link in a message body."""
    return str(message.body).split("/settings/account/email/confirm/")[1].split()[0].strip("/")
