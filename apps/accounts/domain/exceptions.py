from dataclasses import dataclass


class EmailNotConfigured(Exception):
    """This deployment has no way to send email (no mailer or no public
    base URL for the links): password reset is off."""


class EmailNotSent(Exception):
    """The mail relay refused or could not be reached: a failure on our
    side, worth retrying later."""


class EmailRejected(Exception):
    """The email provider refused the email (bad key, sender or address):
    a retry would be refused again until the configuration is fixed."""


class PasswordResetEmailNotFound(Exception):
    """The reset email row a job names is gone (its user was deleted)."""


class BlankResetEmail(Exception):
    """A reset asked for no email: it would match every account without one."""


class InvalidPersonName(Exception):
    pass


@dataclass(frozen=True)
class PasswordFieldError:
    """One field of a refused password change, and the message to show there."""

    field: str
    message: str


class PasswordChangeRefused(Exception):
    """The password was not changed. `errors` is every field that failed."""

    def __init__(self, errors: tuple[PasswordFieldError, ...]) -> None:
        self.errors = errors
        super().__init__(errors[0].message)


class InvalidLoginEmail(Exception):
    """The address cannot be a login email. The message is the one the
    form shows (blank and malformed are different sentences)."""


class EmailUnchanged(Exception):
    def __init__(self) -> None:
        super().__init__("This is already your email.")


class BlankCurrentPassword(Exception):
    def __init__(self) -> None:
        super().__init__("Enter your current password.")


class CurrentPasswordIncorrect(Exception):
    def __init__(self) -> None:
        super().__init__("Your current password is incorrect.")


class PasswordAttemptsExceeded(Exception):
    def __init__(self) -> None:
        super().__init__("Too many attempts. Try again later.")


class ConfirmationQuotaExceeded(Exception):
    """This person, or this address, has had its hour of confirmation mail.
    The message does not say which, or whether the address has an account."""

    def __init__(self) -> None:
        super().__init__("Too many confirmation emails. Try again later.")


class EmailAddressUnavailable(Exception):
    """Another account signs in with this address. The message does not
    say that it is taken."""

    def __init__(self) -> None:
        super().__init__("This email can't be used. Try a different address.")


class ConfirmLinkUnusable(Exception):
    """The confirmation link is expired, used, cancelled, superseded, or
    the address was taken before it was opened. One outcome for all."""


class NoPendingEmailChange(Exception):
    """Resend with nothing waiting."""
