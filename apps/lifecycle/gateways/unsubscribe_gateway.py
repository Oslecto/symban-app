"""The opt-out of the lifecycle emails (K322.3): the signed token in the
unsubscribe link and the EmailOptOut row it writes or removes.

The token is not stored: it is the person's id signed with SECRET_KEY under
its own salt (django.core.signing), so no table and no backfill, and a
rotated key still opens old links through SECRET_KEY_FALLBACKS. It never
expires: an unsubscribe link must work in an old email too.
"""

from django.contrib.auth.models import User
from django.core import signing

from apps.lifecycle.domain.exceptions import InvalidUnsubscribeToken
from apps.lifecycle.models import EmailOptOut

_SALT = "apps.lifecycle.unsubscribe"


def token_for(person_id: int) -> str:
    return signing.dumps(person_id, salt=_SALT)


def person_of(token: str) -> int:
    """The person a token names. Raises InvalidUnsubscribeToken for a token
    we did not sign, and for one whose person is gone."""
    try:
        person_id = signing.loads(token, salt=_SALT)
    except signing.BadSignature as exc:
        raise InvalidUnsubscribeToken() from exc
    if not isinstance(person_id, int) or not User.objects.filter(pk=person_id).exists():
        raise InvalidUnsubscribeToken()
    return person_id


def opt_out(person_id: int) -> None:
    """Idempotent: a second opt-out keeps the first row."""
    EmailOptOut.objects.get_or_create(person_id=person_id)


def opt_in(person_id: int) -> None:
    EmailOptOut.objects.filter(person_id=person_id).delete()


def opted_out(person_id: int) -> bool:
    return EmailOptOut.objects.filter(person_id=person_id).exists()
