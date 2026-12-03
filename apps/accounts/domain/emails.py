from dataclasses import dataclass


@dataclass(frozen=True)
class OutgoingEmail:
    """One email to one person: a plain-text body and its HTML version.
    The sender is the deployment's, not the caller's (DEFAULT_FROM_EMAIL)."""

    to: str
    subject: str
    text: str
    html: str
