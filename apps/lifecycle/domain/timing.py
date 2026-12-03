"""Every delay of the activation and reactivation emails (K322), in one
place: changing one is changing one line here, never the rule. Not an
environment variable: it does not vary per environment, and a typo in the
host's settings would change who gets an email with no PR and no test."""

from datetime import timedelta

# The activation email goes this long after sign-up.
ACTIVATION_DELAY = timedelta(hours=24)
# The reactivation email goes after this long with no write on any card.
REACTIVATION_IDLE = timedelta(days=3)
# Attempts to send one email before it is marked failed.
MAX_ATTEMPTS = 3
# How long a claimed attempt waits before the sweep may try it again.
RETRY_AFTER = timedelta(hours=1)
