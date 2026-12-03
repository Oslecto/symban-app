"""django-oauth-toolkit's token tables (K107): the access tokens it issued."""

import hashlib
from datetime import datetime

from django.utils import timezone
from oauth2_provider.models import AccessToken, Grant, RefreshToken, clear_expired


def find_live_access_token(raw: str) -> AccessToken | None:
    """The unexpired access token whose raw value this is, or None.

    Looked up by the toolkit's checksum (SHA-256 of the raw token), the only
    form it stores. A refresh revokes by deleting the old access token, so a
    row that exists and has not expired is live.
    """
    checksum = hashlib.sha256(raw.encode()).hexdigest()
    tokens = AccessToken.objects.filter(token_checksum=checksum, expires__gt=timezone.now())
    return tokens.only("application_id", "user_id", "resource", "scope").first()


def clear_expired_tokens() -> None:
    """The toolkit's `cleartokens`: expired access, refresh and ID tokens
    and grants, in batches."""
    clear_expired()


def delete_for(application_id: int, user_id: int) -> None:
    """Delete every token and pending code of a person for a client (K107
    D19, revoking the connection): the client can neither call /mcp nor
    refresh, even before the connection check."""
    pair = {"application_id": application_id, "user_id": user_id}
    RefreshToken.objects.filter(**pair).delete()
    AccessToken.objects.filter(**pair).delete()
    Grant.objects.filter(**pair).delete()


def grant_stored_since(application_id: int, user_id: int, since: datetime) -> bool:
    """Whether the toolkit stored an authorization code for this client and
    person since then: the proof that an approval really issued one."""
    return Grant.objects.filter(
        application_id=application_id, user_id=user_id, created__gte=since
    ).exists()
