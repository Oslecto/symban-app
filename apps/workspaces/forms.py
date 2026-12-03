from typing import Any

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from apps.workspaces.domain.entities import Role


class RoleForm(forms.Form):
    """The role picked on a row of the Members page (K141.1)."""

    role = forms.ChoiceField(choices=[(role.value, role.label) for role in Role])

    def clean_role(self) -> Role:
        return Role(self.cleaned_data["role"])


class InviteForm(forms.Form):
    """Who to invite and as what (K141.2): a pasted list of addresses
    (K437), each one split and checked by the use case. Member unless the
    owner picks Owner: an invitation names its role explicitly."""

    # Room for MAX_INVITES_PER_REQUEST long addresses and their separators;
    # the use case refuses more addresses than that.
    emails = forms.CharField(max_length=20_000)
    role = forms.ChoiceField(
        choices=[(role.value, role.label) for role in (Role.MEMBER, Role.OWNER)],
        initial=Role.MEMBER.value,
    )

    def clean_role(self) -> Role:
        return Role(self.cleaned_data["role"])


class SignUpForm(forms.Form):
    """The account an invited person makes on the accept page (K141.3).
    No email field: the account takes the invitation's (`email`), which
    opening the emailed link proves. The password goes through
    AUTH_PASSWORD_VALIDATORS, as on the reset page, compared with that
    email and the name."""

    # Mirrors User.first_name, where the whole name is kept.
    name = forms.CharField(max_length=150)
    password = forms.CharField(strip=False)

    # Any: forwarded untouched to forms.Form, whose own signature is untyped.
    def __init__(self, *args: Any, email: str, **kwargs: Any) -> None:
        self.email = email
        super().__init__(*args, **kwargs)

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean() or {}
        password = cleaned_data.get("password")
        if password:
            # Unsaved: UserAttributeSimilarityValidator compares the
            # password with the account it would make. No username: it is
            # the email, and the error should name what the person knows.
            person = get_user_model()(email=self.email, first_name=cleaned_data.get("name", ""))
            try:
                validate_password(password, user=person)
            except ValidationError as exc:
                self.add_error("password", exc)
        return cleaned_data


# The invitation the sign-up page offered is gone (revoked, accepted or
# expired since): nothing is made and the page offers a workspace instead.
INVITATION_GONE = "This invite no longer works. You can start your own workspace."


class SignupEmailForm(forms.Form):
    """The first step of the public sign-up (K166.2): the address the link
    goes to, and the Turnstile widget's token, which posts under its own
    name. The use case normalises the address and checks the token."""

    CAPTCHA_FIELD = "cf-turnstile-response"

    email = forms.EmailField(max_length=254)

    # Any: forwarded untouched to forms.Form, whose own signature is untyped.
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields[self.CAPTCHA_FIELD] = forms.CharField(required=False)


class SignupFinishForm(SignUpForm):
    """The page behind the sign-up link (K166.2): a name and a password for
    the confirmed `email`, and, when the page offered `invitation_id`, the
    choice to join it (that id) or start a workspace (blank). Any other id,
    such as one the page offered before it was revoked, is refused here,
    before the use case."""

    invitation = forms.IntegerField(required=False)

    # Any: forwarded untouched to forms.Form, whose own signature is untyped.
    def __init__(self, *args: Any, email: str, invitation_id: int | None, **kwargs: Any) -> None:
        self.invitation_id = invitation_id
        super().__init__(*args, email=email, **kwargs)

    def clean_invitation(self) -> int | None:
        chosen: int | None = self.cleaned_data["invitation"]
        if chosen is not None and chosen != self.invitation_id:
            raise ValidationError(INVITATION_GONE)
        return chosen


class TeamNameForm(forms.Form):
    """A team's name on the Teams page (K398.3); normalize_team_name
    (domain) decides what is valid."""

    name = forms.CharField(max_length=200)


class TeamPersonForm(forms.Form):
    """The Teams page's "Add a person": one person of the workspace."""

    person_id = forms.IntegerField(min_value=1, max_value=2**63 - 1)


class TeamLeaderForm(forms.Form):
    """The Leader toggle of a person of a team: the state to end in, so a
    double submit lands there once."""

    leader = forms.TypedChoiceField(choices=[("1", "1"), ("0", "0")], coerce=lambda v: v == "1")
