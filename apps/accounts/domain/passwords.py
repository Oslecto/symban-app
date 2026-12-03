"""The one input a password check refuses before the validators run (K156.2).

Signup, reset and login accept every other string, including tabs, emoji
sequences and long passphrases. Approval #94: reuse those validators, and
do not add a rule they do not have. A NUL is the exception Django's own
password fields already make: the database rejects one, and the message
must not quote the value.
"""

CURRENT_PASSWORD = "current"  # pragma: allowlist secret (a form field name)
NEW_PASSWORD = "new"  # pragma: allowlist secret (a form field name)
CONFIRM_PASSWORD = "confirm"  # pragma: allowlist secret (a form field name)

NULL_CHARACTERS = "Null characters are not allowed."
# detect-secrets reads this message as a password; it is not one (K168).
INCORRECT_CURRENT_PASSWORD = "Your current password is incorrect."  # pragma: allowlist secret
PASSWORDS_DO_NOT_MATCH = "The two passwords don't match."


def password_input_problem(value: str) -> str | None:
    """Why `value` cannot be checked, or None when the validators may see it.

    Only a NUL. The same refusal as a CharField on the reset form.
    """
    if "\x00" in value:
        return NULL_CHARACTERS
    return None
