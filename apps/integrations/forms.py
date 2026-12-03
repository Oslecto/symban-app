"""HTTP input of the integrations page (K134.5). The forms only type the
fields; the rules (name, templates, action rules) are the use cases'."""

from collections.abc import Iterable
from typing import Any

from django import forms
from django.http import QueryDict

from apps.integrations.domain.email import ReplyMode
from apps.integrations.domain.entities import GroupedDone, Preset, Verification
from apps.integrations.domain.form_sending import FormPost
from apps.integrations.domain.public_form import MAX_EXTRA_FIELDS, FieldKind
from apps.integrations.domain.rules import Action

# Ids beyond Postgres' integer would be a 500; the form refuses them.
MAX_ID = 2**31 - 1


def _id_field(*, required: bool = True) -> forms.IntegerField:
    return forms.IntegerField(required=required, min_value=1, max_value=MAX_ID)


# "What sends the requests?" (K135.3): a tool picks one of the webhook
# presets; a public form and an email address (K136.3) are their own. The
# sign-ups of this instance (K321) are not a tool: an operator creates that
# one integration over MCP (create_integration) and names it in the env.
TOOL_PRESETS = tuple(p for p in Preset if p not in (Preset.FORM, Preset.EMAIL, Preset.SIGNUPS))
_KIND_PRESETS = {"form": Preset.FORM.value, "email": Preset.EMAIL.value}


class NewIntegrationForm(forms.Form):
    kind = forms.ChoiceField(
        choices=[("tool", "tool"), ("form", "form"), ("email", "email")], required=False
    )
    preset = forms.ChoiceField(choices=[(p.value, p.value) for p in TOOL_PRESETS], required=False)
    name = forms.CharField(required=False, strip=False)
    column_id = _id_field()

    def clean(self) -> dict[str, Any]:
        """`preset` is what create_integration makes: the form's or the
        email's own, or the tool's (required then). No kind is a tool (the
        K134 dialog)."""
        cleaned = super().clean() or {}
        if cleaned.get("kind") in _KIND_PRESETS:
            cleaned["preset"] = _KIND_PRESETS[cleaned["kind"]]
        elif not cleaned.get("preset"):
            self.add_error("preset", "Choose a tool.")
        return cleaned


# An email integration's tabs (K136.3). The domain checks the senders
# (email.parse_email_edit); this only reads them, one per line.
class EmailSendersForm(forms.Form):
    who = forms.ChoiceField(choices=[("list", "Only these senders"), ("any", "Anyone")])
    allowed_senders = forms.CharField(required=False, strip=False)

    def edit(self) -> dict[str, object]:
        """The edit update_integration takes, in email_json's shape."""
        lines = self.cleaned_data["allowed_senders"].splitlines()
        return {
            "allowed_senders": [line.strip() for line in lines if line.strip()],
            "accept_any": self.cleaned_data["who"] == "any",
        }


class AllowSenderForm(forms.Form):
    # The refused delivery whose sender to let in: never a typed address.
    delivery_id = _id_field()


class EmailRulesForm(forms.Form):
    column_id = _id_field()
    replies = forms.ChoiceField(choices=[(r.value, r.value) for r in ReplyMode])
    on_grouped_done = forms.ChoiceField(choices=[(g.value, g.value) for g in GroupedDone])
    # An unchecked box posts nothing: False.
    keep_attachments = forms.BooleanField(required=False)


class SecretForm(forms.Form):
    verification = forms.ChoiceField(
        choices=[(v.value, v.value) for v in Verification], initial=Verification.HMAC.value
    )


class PastedSecretForm(forms.Form):
    secret = forms.CharField(required=False, strip=False)


class RenameForm(forms.Form):
    # Blank or long: update_integration says what is wrong (K153).
    name = forms.CharField(required=False, strip=False)
    # The tab the person renamed from, to come back to it.
    tab = forms.CharField(required=False)


class EnabledForm(forms.Form):
    enabled = forms.TypedChoiceField(choices=[("1", "on"), ("0", "off")], coerce=lambda v: v == "1")
    # K418: "list" when turned on or off from the board's list, to come back there.
    view = forms.CharField(required=False)


class MappingForm(forms.Form):
    title_template = forms.CharField(required=False, strip=False)
    description_template = forms.CharField(required=False, strip=False)
    group_by_template = forms.CharField(required=False, strip=False)
    # Empty: nobody.
    assignee_agent_id = _id_field(required=False)
    # The example delivery, only for the preview: never stored.
    sample = forms.CharField(required=False, strip=False)


# A rule's select (K326.4): an action, or "move:<column id>" for Move to
# column, which the rules store as {"move_to": <column id>}.
MOVE_CHOICE_PREFIX = "move:"


def rule_choice(stored: object) -> str:
    """The select value of a stored rule."""
    if isinstance(stored, dict):
        return f"{MOVE_CHOICE_PREFIX}{stored.get('move_to')}"
    return str(stored)


class RulesForm(forms.Form):
    """Where new tasks go (K153), what a done group does, where `close`
    moves tasks (empty: the last column), one `rule:<value>` field per
    action value the integration knows and, for generic JSON (K326.4), its
    Event field and a rule to add (`new_rule_value`, `new_rule_action`)."""

    column_id = _id_field()
    on_grouped_done = forms.ChoiceField(choices=[(g.value, g.value) for g in GroupedDone])
    close_column_id = _id_field(required=False)

    def __init__(
        self,
        data: Any,  # Any: a QueryDict
        events: Iterable[str],
        column_ids: Iterable[int] = (),
        *,
        event_field: bool = False,
    ) -> None:
        super().__init__(data)
        self.events = tuple(events)
        self.event_field = event_field
        choices = [(a.value, a.value) for a in Action if a is not Action.MOVE] + [
            (f"{MOVE_CHOICE_PREFIX}{column_id}", "move") for column_id in column_ids
        ]
        for event in self.events:
            self.fields[f"rule:{event}"] = forms.ChoiceField(choices=choices)
        if event_field:
            self.fields["action_path"] = forms.CharField(required=False)
            self.fields["new_rule_value"] = forms.CharField(required=False)
            self.fields["new_rule_action"] = forms.ChoiceField(choices=choices, required=False)

    def action_rules(self) -> dict[str, object]:
        """The rules as update_integration reads them; a rule added under a
        value already listed replaces it."""
        chosen = {event: self.cleaned_data[f"rule:{event}"] for event in self.events}
        added = self.cleaned_data.get("new_rule_value", "")
        if added and self.cleaned_data.get("new_rule_action"):
            chosen[added] = self.cleaned_data["new_rule_action"]
        return {event: _rule(choice) for event, choice in chosen.items()}


def _rule(choice: str) -> object:
    if choice.startswith(MOVE_CHOICE_PREFIX):
        return {"move_to": int(choice.removeprefix(MOVE_CHOICE_PREFIX))}
    return choice


# The public form's page (K135.2): its fields come from the form's own
# definition, so the domain checks them (public_form.read_answers); this
# only reads the POST into plain text, the last value of a repeated name.
TOKEN_FIELD = "token"
CAPTCHA_FIELD = "cf-turnstile-response"  # the name Turnstile's widget posts


def form_post(data: QueryDict) -> FormPost:
    return FormPost(
        token=data.get(TOKEN_FIELD, ""),
        captcha=data.get(CAPTCHA_FIELD, ""),
        values={name: data.get(name, "") for name in data},
    )


# The Form tab of a public form (K135.3) posts the whole form: its texts,
# the three fixed fields' labels and the extras as `extra-<n>-<part>`
# rows. The domain checks it (public_form.parse_form_edit); this only
# reads the POST into the form's JSON, and applies Add field / Remove.
KIND_LABELS = {
    FieldKind.SHORT_TEXT: "Short text",
    FieldKind.LONG_TEXT: "Long text",
    FieldKind.EMAIL: "Email",
    FieldKind.CHOICE: "Choice",
}


class FormConfigForm(forms.Form):
    column_id = _id_field()
    # "Add field" posts add_field with the kind picked next to it; Remove
    # posts the extra's row.
    add_field = forms.BooleanField(required=False)
    add_kind = forms.ChoiceField(choices=[(k.value, k.value) for k in FieldKind], required=False)
    remove = forms.IntegerField(required=False, min_value=0, max_value=MAX_EXTRA_FIELDS)

    def added(self) -> str:
        """The kind of the field to add, or "" for none."""
        if not self.cleaned_data.get("add_field"):
            return ""
        return str(self.cleaned_data.get("add_kind") or FieldKind.SHORT_TEXT.value)


def typed_form(data: QueryDict) -> dict[str, object]:
    """The form as typed, in form_json's shape. A checkbox left out is
    false; a choice's options are one per line. The subject is always
    required, so it posts no checkbox."""
    return {
        "title": data.get("title", ""),
        "intro": data.get("intro", ""),
        "success": data.get("success", ""),
        "subject": {"label": data.get("subject_label", ""), "required": True},
        "details": {
            "label": data.get("details_label", ""),
            "required": "details_required" in data,
        },
        "email": {"label": data.get("email_label", ""), "required": "email_required" in data},
        "fields": [_typed_extra(data, n) for n in _extra_rows(data)],
        "group_repeats": "group_repeats" in data,
    }


def _extra_rows(data: QueryDict) -> list[int]:
    # One more row than the domain takes, so too many is its error.
    return [n for n in range(MAX_EXTRA_FIELDS + 1) if f"extra-{n}-kind" in data]


def _typed_extra(data: QueryDict, n: int) -> dict[str, object]:
    extra: dict[str, object] = {
        "label": data.get(f"extra-{n}-label", ""),
        "kind": data.get(f"extra-{n}-kind", ""),
        "required": f"extra-{n}-required" in data,
    }
    if extra["kind"] == FieldKind.CHOICE:
        extra["options"] = [
            line.strip() for line in data.get(f"extra-{n}-options", "").splitlines() if line.strip()
        ]
    return extra


def with_new_field(form: dict[str, object], kind: str) -> dict[str, object]:
    """`form` with one more extra of `kind`, named "New <kind>" (with a
    number when taken); a choice starts with one option."""
    extras = list(_extras(form))
    taken = {str(field.get("label", "")).casefold() for field in extras}
    base = f"New {KIND_LABELS[FieldKind(kind)].lower()}"
    label, n = base, 1
    while label.casefold() in taken:
        n += 1
        label = f"{base} {n}"
    field: dict[str, object] = {"label": label, "kind": kind, "required": False}
    if kind == FieldKind.CHOICE:
        field["options"] = ["Option 1"]
    return {**form, "fields": [*extras, field]}


def without_field(form: dict[str, object], index: int) -> dict[str, object]:
    extras = list(_extras(form))
    return {**form, "fields": [f for n, f in enumerate(extras) if n != index]}


def _extras(form: dict[str, object]) -> list[dict[str, object]]:
    extras = form["fields"]
    assert isinstance(extras, list)  # typed_form's own shape
    return extras


def embed_origins(data: QueryDict) -> list[str]:
    """The Share tab's sites, one per line, blank lines dropped."""
    return [line.strip() for line in data.get("embed_origins", "").splitlines() if line.strip()]
