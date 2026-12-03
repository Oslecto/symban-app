"""A public form page's submission token (K135.2, ADR-003): a random nonce
signed with SECRET_KEY and a timestamp (Django's TimestampSigner), issued
by the GET without writing anything. The POST reads the nonce back; its
hash keys the delivery, so the same page sent twice is one task.

It stands in for the CSRF token the page cannot use (a cookie in a
third-party iframe is blocked by Safari): it proves the POST comes from a
page we served for this form, at most TOKEN_MAX_AGE ago.
"""

import secrets

from django.core import signing

from apps.integrations.domain.exceptions import FormPageExpired
from apps.integrations.domain.form_sending import TOKEN_MAX_AGE

_SALT = "apps.integrations.public_form"


def issue(public_id: str) -> str:
    return signing.dumps({"form": public_id, "nonce": secrets.token_urlsafe(16)}, salt=_SALT)


def read(token: str, public_id: str) -> str:
    """The token's nonce. Raises FormPageExpired for a token too old, not
    signed by us, or issued for another form."""
    try:
        data = signing.loads(token, salt=_SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature as exc:  # SignatureExpired is one too
        raise FormPageExpired() from exc
    if not isinstance(data, dict) or data.get("form") != public_id:
        raise FormPageExpired()
    nonce = data.get("nonce")
    if not isinstance(nonce, str) or not nonce:
        raise FormPageExpired()
    return nonce
