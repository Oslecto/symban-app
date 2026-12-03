from django import forms
from django.core.files.uploadedfile import UploadedFile

from apps.agents.domain.entities import AgentColor
from apps.agents.domain.exceptions import ImageTooLarge
from apps.agents.domain.images import check_image_size

# (key, swatch name) in AgentColor order: the key is what the form posts and
# the name is what a screen reader says for the swatch.
PALETTE_CHOICES: list[tuple[str, str]] = [
    (color.value, color.value.title()) for color in AgentColor
]


class AgentEditForm(forms.Form):
    """An agent's Profile form (K109) and a board's New agent (K409.2).
    Accepts anything: name and color rules live in the domain validators
    create_agent and update_agent apply."""

    name = forms.CharField(required=False, strip=False)
    color = forms.CharField(required=False)


class AgentImageForm(forms.Form):
    """The Image field of an agent's modal (K219.2): an upload, or Remove.
    Only the size is checked here, before the file is read into memory;
    the type and the pixels are update_agent's (domain.process_avatar)."""

    image = forms.FileField(required=False)
    remove_image = forms.BooleanField(required=False)

    def clean_image(self) -> UploadedFile | None:
        upload: UploadedFile | None = self.cleaned_data["image"]
        if upload is not None and upload.size is not None:
            try:
                check_image_size(upload.size)
            except ImageTooLarge as exc:
                raise forms.ValidationError(str(exc)) from exc
        return upload

    def image_bytes(self) -> bytes | None:
        """What update_agent takes: b"" for Remove, the upload's bytes, or
        None to leave the image as it is. Call after is_valid()."""
        if self.cleaned_data["remove_image"]:
            return b""
        upload: UploadedFile | None = self.cleaned_data["image"]
        return None if upload is None else upload.read()


class WebhookForm(forms.Form):
    """The webhook fields of an agent's card. Accepts anything: the rules
    live in normalize_webhook_url and normalize_webhook_authorization, which
    set_agent_webhook applies."""

    webhook_url = forms.CharField(required=False, strip=False)
    webhook_authorization = forms.CharField(required=False, strip=False)

    def clean_webhook_authorization(self) -> str | None:
        # Write-only: the field always renders empty, so "" means "remove
        # it". A post without the field (a URL-only form) means "keep it",
        # which set_agent_webhook spells None.
        if "webhook_authorization" not in self.data:
            return None
        value: str = self.cleaned_data["webhook_authorization"]
        return value


class WorkspaceTokenForm(forms.Form):
    """The "Issue token" form. Only Django's own checks run here (a NUL
    character); the label rules live in normalize_token_label, which
    issue_workspace_token applies."""

    label = forms.CharField(required=False, strip=False)


class WorkspaceWebhookForm(WebhookForm):
    """The workspace webhook section (K31.6): the agent form's URL and
    write-only Authorization fields, plus the manager agent. Only Django's
    own checks run here (a NUL character, a manager that is not a number);
    the rules live in set_workspace_webhook."""

    # Bounded to a BigAutoField id: a larger number would reach the
    # database and fail there (out of range) instead of being refused here.
    manager_agent_id = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
