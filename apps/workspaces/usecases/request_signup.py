"""Someone asked for an account on the public sign-up page (K166.1)."""

import logging
from datetime import datetime

from django.conf import settings
from django.db import transaction
from django.utils.timezone import now

from apps.accounts.domain.email_change import normalize_login_email
from apps.integrations.domain.exceptions import RateLimitUnavailable
from apps.integrations.gateways import captcha_gateway, ratelimit_gateway
from apps.workspaces.domain.signup import (
    CAPTCHA_ACTION,
    EMAIL_DAY_LIMIT,
    EMAIL_HOUR_LIMIT,
    IP_LIMIT,
    SignupRequest,
    email_bucket,
    ip_bucket,
)
from apps.workspaces.gateways import queue_gateway, signup_gateway
from apps.workspaces.usecases import _signups
from core.user_action import user_action

logger = logging.getLogger(__name__)


# UI-only (ADR-001, "Sign up"): a person without an account proves their
# address by email; an agent has neither, and a tool would let a token
# email anyone or mint accounts.
@user_action(ui_only=True)
def execute(request: SignupRequest) -> None:
    """Record the request and queue its email; the worker decides what the
    email says (send_signup_email).

    In order: sign-up open (SignupClosed), a valid address
    (InvalidLoginEmail), Cloudflare Turnstile (SpamCheckFailed, or
    SpamCheckUnavailable: it fails closed), then the rate limits: 5 an hour
    per connection, 3 an hour and 10 a day per address. Over a limit, or
    with the limits' cache down, nothing is written or sent and the caller
    answers as if it had been: the page says "Check your email" in every
    case. A refused spam check counts against no limit, so a bot cannot
    use up someone's address.

    The same work for every address that passes (one row, one job),
    whether it has an account or not: the response must not tell them
    apart.
    """
    _signups.ensure_open()
    email = normalize_login_email(request.email)
    captcha_gateway.verify(
        request.captcha, request.client_ip, request.hostname, action=CAPTCHA_ACTION
    )
    at = now()
    if _over_a_limit(email, request.client_ip, at):
        return
    with transaction.atomic():
        pending_id = signup_gateway.create(email, at, request.device_id)
        queue_gateway.enqueue_signup_email(pending_id)


def _over_a_limit(email: str, client_ip: str, at: datetime) -> bool:
    """Count this request; True when it is over a limit or the counters
    cannot be reached. The address is not counted once the connection is
    over: a flood from one machine does not use up the addresses it names."""
    secret = settings.SECRET_KEY
    try:
        if ratelimit_gateway.hit(IP_LIMIT, ip_bucket(secret, client_ip), at) > IP_LIMIT.limit:
            return True
        name = email_bucket(secret, email)
        over_hour = ratelimit_gateway.hit(EMAIL_HOUR_LIMIT, name, at) > EMAIL_HOUR_LIMIT.limit
        over_day = ratelimit_gateway.hit(EMAIL_DAY_LIMIT, name, at) > EMAIL_DAY_LIMIT.limit
    except RateLimitUnavailable:
        logger.warning("Sign-up rate limit: Redis unreachable, nothing sent.")
        return True
    return over_hour or over_day
