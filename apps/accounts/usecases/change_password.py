"""Change the signed-in person's password (K156.2).

UI-only (ADR-001, "Account password"): the page acts only on request.user.
An agent has no password and must not set one on a person.
"""

from typing import TYPE_CHECKING

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from apps.accounts.domain.exceptions import (
    PasswordAttemptsExceeded,
    PasswordChangeRefused,
    PasswordFieldError,
)
from apps.accounts.domain.passwords import (
    CONFIRM_PASSWORD,
    CURRENT_PASSWORD,
    INCORRECT_CURRENT_PASSWORD,
    NEW_PASSWORD,
    PASSWORDS_DO_NOT_MATCH,
    password_input_problem,
)
from apps.accounts.gateways import account_gateway, password_attempt_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from django.contrib.auth.models import User


@sensitive_variables()
def _reject_malformed(errors: list[PasswordFieldError], field: str, raw_password: str) -> bool:
    problem = password_input_problem(raw_password)
    if problem is None:
        return False
    errors.append(PasswordFieldError(field, problem))
    return True


@sensitive_variables()
def _policy_errors(user: "User", raw_password: str) -> tuple[PasswordFieldError, ...]:
    try:
        validate_password(raw_password, user)
    except ValidationError as exc:
        return tuple(PasswordFieldError(NEW_PASSWORD, message) for message in exc.messages)
    return ()


@sensitive_variables()
def _check_current_password(
    errors: list[PasswordFieldError], user: "User", user_id: int, current_password: str
) -> None:
    """Five failures in fifteen minutes, shared with the email form.

    A NUL never reaches here. A counter that cannot be read refuses the
    check, the same as a full counter, and does not hash the password.
    """
    if password_attempt_gateway.blocked(user_id):
        errors.append(PasswordFieldError(CURRENT_PASSWORD, str(PasswordAttemptsExceeded())))
        return
    if not account_gateway.password_matches(user, current_password):
        password_attempt_gateway.record_failure(user_id)
        errors.append(PasswordFieldError(CURRENT_PASSWORD, INCORRECT_CURRENT_PASSWORD))
        return
    password_attempt_gateway.clear(user_id)


@sensitive_variables()
def _rejections(
    user: "User",
    user_id: int,
    current_password: str,
    new_password: str,
    confirm_password: str,
) -> tuple[PasswordFieldError, ...]:
    errors: list[PasswordFieldError] = []
    current_blocked = _reject_malformed(errors, CURRENT_PASSWORD, current_password)
    new_blocked = _reject_malformed(errors, NEW_PASSWORD, new_password)
    confirm_blocked = _reject_malformed(errors, CONFIRM_PASSWORD, confirm_password)
    if not current_blocked:
        _check_current_password(errors, user, user_id, current_password)
    if not new_blocked:
        errors.extend(_policy_errors(user, new_password))
    if not new_blocked and not confirm_blocked and new_password != confirm_password:
        errors.append(PasswordFieldError(CONFIRM_PASSWORD, PASSWORDS_DO_NOT_MATCH))
    return tuple(errors)


@user_action(ui_only=True)
# __ALL__: a narrower list would unmask the hasher frames below, whose
# locals are named password and raw_password. Django applies it only with
# DEBUG off; SensitiveReporterFilter keeps that on for every page.
@sensitive_variables()
def execute(
    user_id: int, current_password: str, new_password: str, confirm_password: str
) -> "User":
    """Set this person's password, or refuse with one error per failed field.

    There is no timeline for an account change (same as renaming). The new
    hash is what ends every other session; the view keeps this one.
    """
    user = account_gateway.get_user(user_id)
    errors = _rejections(user, user_id, current_password, new_password, confirm_password)
    if errors:
        raise PasswordChangeRefused(errors)
    with transaction.atomic():
        return account_gateway.set_password(user, new_password)
