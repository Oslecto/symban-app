"""Cloudflare Turnstile's server-side check of a public form's sending
(K135.2, ADR-003). The page's widget gives a one-use token; this asks
Cloudflare's siteverify whether it is good, for this site and this action.

Fails closed: a sending Cloudflare cannot vouch for in TIMEOUT_SECONDS is
not taken (SpamCheckUnavailable). Nothing of the answers goes to
Cloudflare: only the token, our secret and the sender's IP, which its
widget already saw.
"""

import json
import logging
import urllib.error
import urllib.request
from http.client import HTTPException
from urllib.parse import urlencode

from django.conf import settings

from apps.integrations.domain.exceptions import SpamCheckFailed, SpamCheckUnavailable
from core import spam_check

logger = logging.getLogger(__name__)

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TIMEOUT_SECONDS = 3
# The widget's data-action on the public form's page: a token made for
# another form action (another site's widget with our key, or our sign-up
# page, K166.1) is refused.
ACTION = "public-form"
_MAX_ANSWER_BYTES = 16 * 1024
# The longest token Turnstile issues (its docs: 2048 characters).
_MAX_TOKEN_LENGTH = 2048


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would carry our secret somewhere else."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def verify(token: str, remote_ip: str, hostname: str, *, action: str = ACTION) -> None:
    """Pass when Cloudflare vouches for `token` on `hostname`, made by the
    widget whose data-action is `action`. Raises
    SpamCheckFailed (no token, or Cloudflare says no) or
    SpamCheckUnavailable (no answer in time, or one we cannot read)."""
    if not token or len(token) > _MAX_TOKEN_LENGTH:
        raise SpamCheckFailed()
    secret = str(settings.TURNSTILE_SECRET_KEY)
    answer = _siteverify(secret, token, remote_ip)
    if answer.get("success") is not True:
        raise SpamCheckFailed()
    if secret in spam_check.TEST_SECRETS:
        # Their answers carry a fixed hostname and no action (dev only:
        # prod.py refuses them).
        return
    if answer.get("hostname") != hostname or answer.get("action") != action:
        raise SpamCheckFailed()


def _siteverify(secret: str, token: str, remote_ip: str) -> dict[str, object]:
    body = urlencode({"secret": secret, "response": token, "remoteip": remote_ip}).encode()
    request = urllib.request.Request(
        VERIFY_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    # Proxies from the environment are ignored: the secret goes to Cloudflare only.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects)
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read(_MAX_ANSWER_BYTES)
    except urllib.error.HTTPError as exc:
        exc.close()
        logger.warning("Turnstile siteverify answered %s; the sending is refused.", exc.code)
        raise SpamCheckUnavailable() from None
    except (OSError, HTTPException) as exc:
        # Timeouts, refused connections and TLS errors are OSError. The
        # exception's text is not logged: it may name the request.
        logger.warning("Turnstile siteverify unreachable (%s).", type(exc).__name__)
        raise SpamCheckUnavailable() from None
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        logger.warning("Turnstile siteverify answered something that is not JSON.")
        raise SpamCheckUnavailable()
    return answer
