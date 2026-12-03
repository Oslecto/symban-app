from django import forms


class NameForm(forms.Form):
    """The Account page's name. Accepts anything: normalize_person_name
    rejects a blank or oversized name, so every caller shares one message."""

    name = forms.CharField(required=False, strip=False)


class AccountPasswordForm(forms.Form):
    """Current, new and confirmation. Anything Django accepts as text.

    A NUL is Django's own error ("Null characters are not allowed.") and
    the value stays out of cleaned_data, the same as the reset form.
    Empty fields use the account page's own required copy. Every other
    string, including a long one, reaches the use case.
    """

    old_password = forms.CharField(
        required=True,
        strip=False,
        error_messages={"required": "Enter your current password."},
    )
    new_password1 = forms.CharField(
        required=True,
        strip=False,
        error_messages={"required": "Enter a new password."},
    )
    new_password2 = forms.CharField(
        required=True,
        strip=False,
        error_messages={"required": "Confirm the new password."},
    )


class EmailChangeForm(forms.Form):
    """The Account page's new sign-in email and current password.

    Format, sameness and the password check live in the use case, so a
    blank value is valid here. A NUL or a value past what the column or the
    hasher will accept is refused without quoting it.
    """

    new_email = forms.CharField(
        required=False,
        strip=False,
        max_length=254,
        error_messages={
            "max_length": "Enter a valid email address.",
            "null_characters_not_allowed": "Enter a valid email address.",
        },
    )
    current_password = forms.CharField(
        required=False,
        strip=False,
        max_length=4096,
        error_messages={
            "max_length": "Your current password is incorrect.",
            "null_characters_not_allowed": "Your current password is incorrect.",
        },
    )


class PasswordResetRequestForm(forms.Form):
    """The "Reset your password" form: one email, checked for format only.
    Whether it has an account is never said (the next page is the same)."""

    email = forms.EmailField(max_length=254)


class AccountPhotoForm(forms.Form):
    """The Account page's photo (K219.3): only that a file came. Its type,
    size and pixels are the domain's (agents.domain.images)."""

    photo = forms.FileField(
        error_messages={
            "required": "Choose an image to upload.",
            "empty": "This file is not an image we can read.",
        }
    )


def _flag(value: str) -> bool:
    return value == "1"


class NotificationPreferencesForm(forms.Form):
    """Both choices, posted by the Account page script as "0" or "1"
    (K232.1). Both are required: the script always sends the whole choice,
    so saving one never guesses the other."""

    browser = forms.TypedChoiceField(choices=[("0", "Off"), ("1", "On")], coerce=_flag)
    sound = forms.TypedChoiceField(choices=[("0", "Off"), ("1", "On")], coerce=_flag)
