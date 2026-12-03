"""The confirmation link's token and the email that carries it (K156.3)."""

import secrets

from django.views.decorators.debug import sensitive_variables

from apps.accounts.domain.email_change import confirmation_idempotency_key, hash_token
from apps.accounts.gateways import email_change_gateway, email_gateway


def issue_token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(32)
    return raw, hash_token(raw)


@sensitive_variables()
def send_confirmation(to: str, token: str, pending_id: int, token_hash: str) -> None:
    link = email_change_gateway.confirmation_link(token)
    message = email_gateway.email_change_confirmation(to, link)
    email_gateway.send(
        message, idempotency_key=confirmation_idempotency_key(pending_id, token_hash)
    )
