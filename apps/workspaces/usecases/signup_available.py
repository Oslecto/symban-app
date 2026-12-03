"""Whether people can create an account here (K166.1)."""

from apps.workspaces.usecases import _signups
from core.user_action import user_action


# UI-only (ADR-001, "Sign up"): it only decides what the login and home
# pages offer.
@user_action(ui_only=True)
def execute() -> bool:
    """True when sign-up is switched on (SIGNUP_ENABLED, off by default)
    and this deployment can send email and check for bots. Otherwise the
    pages offer no "Create account" and the sign-up URLs 404."""
    return _signups.is_open()
