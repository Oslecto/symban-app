from typing import Any

from django import forms
from django.http import QueryDict

from apps.agents.domain.actors import Actor, ActorKind
from apps.tasks.domain.checklists import ChecklistItemChange
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.work_reports import DEFAULT_REPORT_DAYS, REPORT_DAYS
from core.ids import parse_positive_id


class AddTaskForm(forms.Form):
    """The inline '+ Add task' box. Accepts anything: the title rules
    (required, one line, length) live in normalize_task_title, so the UI and
    the MCP tool reject the same input with the same message."""

    title = forms.CharField(required=False, strip=False)


class AssigneeForm(forms.Form):
    """A picker choice or a chip's remove button: "person:<id>" or "agent:<id>",
    parsed once here into the Actor the use cases take."""

    assignee = forms.CharField()

    def clean_assignee(self) -> Actor:
        kind, _, raw_id = self.cleaned_data["assignee"].partition(":")
        actor_id = parse_positive_id(raw_id)
        if kind not in {ActorKind.PERSON, ActorKind.AGENT} or actor_id is None:
            raise forms.ValidationError("Choose a person or an agent.")
        return Actor(ActorKind(kind), actor_id)


class EditTaskForm(forms.Form):
    """The task modal's inline edit: the title or the description. A field
    that is not posted stays as it is, so it parses into None in the
    TaskEdit; the title rules live in the domain (task_changes)."""

    title = forms.CharField(required=False, strip=False)
    description = forms.CharField(required=False, strip=False)

    def clean(self) -> dict[str, object]:
        cleaned = super().clean() or {}
        if not self.posted_fields():
            raise forms.ValidationError("Give a title or a description.")
        return cleaned

    def posted_fields(self) -> list[str]:
        return [name for name in ("title", "description") if name in self.data]

    def edit(self) -> TaskEdit:
        posted = self.posted_fields()
        return TaskEdit(
            title=self.cleaned_data["title"] if "title" in posted else None,
            description=self.cleaned_data["description"] if "description" in posted else None,
        )


class FieldValueForm(forms.Form):
    """One editor of the open card's Fields section (K257.3): a field's key
    and its value as typed. The value rules live in the domain
    (field_values.parse_value); an empty value clears it."""

    key = forms.CharField()
    value = forms.CharField(required=False, strip=False)

    def edit(self) -> TaskEdit:
        return TaskEdit(fields={self.cleaned_data["key"]: self.cleaned_data["value"]})


class MoveTaskForm(forms.Form):
    """A drop on the board (column + index) or the task modal's "Move to"
    (column only: the bottom)."""

    column_id = forms.IntegerField(min_value=1)
    position = forms.IntegerField(min_value=0, required=False)


class AnswerApprovalForm(forms.Form):
    """The wait box's buttons: approve (the action label) or reply. The
    text rules (a reply needs text, length) live in normalize_answer, so
    the UI and the MCP tools reject the same input with the same message."""

    action = forms.ChoiceField(choices=[("approve", "approve"), ("reply", "reply")])
    text = forms.CharField(required=False, strip=False)
    # K269.2: the option keys checked; which exist is the use case's to say
    # (normalize_choices), as for the MCP approve tool.
    choices = forms.Field(required=False, widget=forms.SelectMultiple)
    # Set by the modal's options: there an approval must name one, since
    # none would quietly take the recommended option the person unchecked.
    choose = forms.BooleanField(required=False)

    def clean_action(self) -> bool:
        """True to approve, False to reply."""
        return self.cleaned_data["action"] == "approve"

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if "action" not in cleaned:
            return cleaned
        if not cleaned["action"]:
            # "Reply instead" posts the checked options too; a reply has none.
            cleaned["choices"] = []
        elif cleaned["choose"] and not cleaned["choices"]:
            self.add_error("choices", "Choose at least one option.")
        return cleaned

    def choice_error(self) -> str:
        """The only refusal the wait box shows in place; "" for none."""
        errors = self.errors.get("choices")
        return str(errors[0]) if errors and set(self.errors) == {"choices"} else ""


class CommentForm(forms.Form):
    """The task modal's comment box. Accepts anything: the comment rules
    (required, length, line breaks kept) live in normalize_comment, so the
    UI and the MCP add_comment tool reject the same input the same way."""

    text = forms.CharField(required=False, strip=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # Any: Form's own signature.
        super().__init__(*args, **kwargs)
        # Django's CharField refuses a NUL on its own, which left the form
        # invalid (K36). normalize_comment refuses it, with the MCP message.
        self.fields["text"].validators = []


class MentionsSeenForm(forms.Form):
    """Opening the @ panel (K115.5): the newest mention id it showed. The
    cap keeps a made-up number out of the database's range."""

    until = forms.IntegerField(min_value=0, max_value=2**63 - 1)


class ChecklistItemForm(forms.Form):
    """A click on a checkbox of the description (K34): which item, its text
    as the page shows it, and the state it should end in ("true"/"false",
    posted by tasks/checklist.js, never a toggle)."""

    item = forms.IntegerField(min_value=0)
    item_text = forms.CharField(required=False, strip=False)
    checked = forms.TypedChoiceField(
        choices=[("true", "true"), ("false", "false")], coerce=lambda value: value == "true"
    )

    def change(self) -> ChecklistItemChange:
        data = self.cleaned_data
        return ChecklistItemChange(data["item"], data["item_text"], data["checked"])


class ParentForm(forms.Form):
    """The task modal's Parent picker and "Remove from parent" (K54.4):
    a task id, or empty for none. The link rules are set_task_parent's."""

    parent_id = forms.IntegerField(min_value=1, required=False)


class _TaskIdsField(forms.Field):
    """Every value of a repeated field as a task id; blanks (the picker's
    "Add dependency…") left out."""

    widget = forms.MultipleHiddenInput

    def to_python(self, value: list[str] | None) -> list[int]:
        try:
            ids = [int(item) for item in value or () if item != ""]
        except ValueError as exc:
            raise forms.ValidationError("Give task ids.") from exc
        if any(task_id < 1 for task_id in ids):
            raise forms.ValidationError("Give task ids.")
        return ids


class DependenciesForm(forms.Form):
    """The detail's "Depends on" block (K212): the whole list, as each of
    its forms posts it (the ones kept, plus the one picked). The rules are
    set_task_dependencies'."""

    depends_on = _TaskIdsField(required=False)


class LabelForm(forms.Form):
    """Name and palette colour from the labels popover. The rules live in
    the tag use cases, so this accepts anything and the view shows their
    sentence."""

    name = forms.CharField(required=False, strip=False)
    color = forms.CharField(required=False, strip=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # Any: Form's own signature.
        super().__init__(*args, **kwargs)
        # Django's CharField refuses a NUL on its own. The tag use cases
        # refuse it, with the message the popover shows.
        self.fields["name"].validators = []
        self.fields["color"].validators = []


class LabelToggleForm(forms.Form):
    """A checkbox on a board label. Checked posts "1" after a hidden "0";
    unchecked posts only "0". Already attached or not is a no-op in the
    use case."""

    attached = forms.CharField(required=False)

    def clean_attached(self) -> bool:
        data = self.data
        if not isinstance(data, QueryDict):
            return False
        return "1" in data.getlist("attached")


class ReportForm(forms.Form):
    """The Reports page's query (K400.2): the period, the grouping and, for
    "By column" (K407.2), the board. Anything else reads as the defaults,
    as a link with no query does."""

    days = forms.TypedChoiceField(
        choices=[(str(days), str(days)) for days in REPORT_DAYS], coerce=int, required=False
    )
    view = forms.ChoiceField(
        choices=[("people", "people"), ("boards", "boards"), ("columns", "columns")],
        required=False,
    )
    board = forms.IntegerField(min_value=1, required=False)

    def query(self) -> tuple[int, str, int | None]:
        if not self.is_valid():
            return DEFAULT_REPORT_DAYS, "people", None
        return (
            self.cleaned_data["days"] or DEFAULT_REPORT_DAYS,
            self.cleaned_data["view"] or "people",
            self.cleaned_data["board"],
        )
