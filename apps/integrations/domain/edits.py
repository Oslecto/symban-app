from collections.abc import Mapping as MappingOf
from dataclasses import dataclass, fields

from apps.integrations.domain.email import (
    EmailEdit,
    EmailSettings,
    apply_email_edit,
    email_json,
    parse_email_edit,
)
from apps.integrations.domain.entities import GroupedDone, Mapping
from apps.integrations.domain.exceptions import (
    ClosingColumnIsDestination,
    EmailMappingIsFixed,
    EmptyIntegrationEdit,
    FormMappingIsFixed,
    NotAForm,
    NotAnEmailIntegration,
)
from apps.integrations.domain.public_form import (
    FormEdit,
    PublicForm,
    apply_form_edit,
    form_json,
    parse_form_edit,
)
from apps.integrations.domain.rules import Rule, parse_action_path, parse_action_rules
from apps.integrations.domain.validators import (
    normalize_integration_name,
    parse_grouped_done,
    validate_mapping,
)


@dataclass(frozen=True)
class AssigneeChange:
    """A new assignee for the integration's tasks: an agent, or None for
    nobody. The edit holds None instead of this to keep the assignee."""

    agent_id: int | None


@dataclass(frozen=True)
class CloseColumnChange:
    """Where `close` rules move the group's task: a column of the board,
    or None for its last column."""

    column_id: int | None


@dataclass(frozen=True)
class IntegrationEdit:
    """What an edit changes; a field left None keeps its value."""

    name: str | None = None
    column_id: int | None = None
    title_template: str | None = None
    description_template: str | None = None
    group_by_template: str | None = None
    assignee: AssigneeChange | None = None
    on_grouped_done: GroupedDone | None = None
    action_rules: MappingOf[str, Rule] | None = None
    close_column: CloseColumnChange | None = None
    form: FormEdit | None = None
    email: EmailEdit | None = None
    action_path: str | None = None


@dataclass(frozen=True)
class IntegrationSettings:
    """An integration's editable values, as stored."""

    name: str
    column_id: int
    mapping: Mapping
    assignee_agent_id: int | None
    on_grouped_done: GroupedDone
    action_rules: MappingOf[str, Rule]
    close_column_id: int | None
    # A public form's page and fields (K135); None for every other preset.
    form: PublicForm | None = None
    # An email integration's settings (K136); None for every other preset.
    email: EmailSettings | None = None
    # Generic JSON's event field (K326.4); empty for none.
    action_path: str = ""


def parse_integration_edit(
    *,
    name: str | None = None,
    column_id: int | None = None,
    title_template: str | None = None,
    description_template: str | None = None,
    group_by_template: str | None = None,
    assignee: AssigneeChange | None = None,
    on_grouped_done: str | None = None,
    action_rules: object | None = None,
    close_column: CloseColumnChange | None = None,
    form: object | None = None,
    email: object | None = None,
    action_path: str | None = None,
) -> IntegrationEdit:
    """Validate the given fields with the rules of a new integration.
    Raises EmptyIntegrationEdit when none is given, or the field's error."""
    edit = IntegrationEdit(
        name=None if name is None else normalize_integration_name(name),
        column_id=column_id,
        title_template=title_template,
        description_template=description_template,
        group_by_template=group_by_template,
        assignee=assignee,
        on_grouped_done=None if on_grouped_done is None else parse_grouped_done(on_grouped_done),
        action_rules=None if action_rules is None else parse_action_rules(action_rules),
        close_column=close_column,
        form=None if form is None else parse_form_edit(form),
        email=None if email is None else parse_email_edit(email),
        action_path=None if action_path is None else parse_action_path(action_path),
    )
    if all(getattr(edit, field.name) is None for field in fields(edit)):
        raise EmptyIntegrationEdit()
    # Each given template is checked on its own: a blank stand-in title
    # keeps the title rule from firing when only another template changes.
    validate_mapping(
        Mapping(
            title_template if title_template is not None else "-",
            description_template or "",
            group_by_template or "",
        )
    )
    return edit


def check_edit_fits(edit: IntegrationEdit, current: IntegrationSettings) -> None:
    """Only a public form has a form and only an email integration email
    settings; their templates are fixed and they assign nobody (K135, K136:
    what strangers send never starts an agent). Raises NotAForm,
    NotAnEmailIntegration, FormMappingIsFixed or EmailMappingIsFixed."""
    if edit.form is not None and current.form is None:
        raise NotAForm()
    if edit.email is not None and current.email is None:
        raise NotAnEmailIntegration()
    if current.form is None and current.email is None:
        return
    templates = (edit.title_template, edit.description_template, edit.group_by_template)
    assigns = edit.assignee is not None and edit.assignee.agent_id is not None
    if assigns or any(template is not None for template in templates):
        raise FormMappingIsFixed() if current.form is not None else EmailMappingIsFixed()


def apply_edit(edit: IntegrationEdit, current: IntegrationSettings) -> IntegrationSettings:
    """The settings after the edit: each field from the edit, or kept.
    Raises InvalidForm when the form edit leaves two fields one label."""
    return IntegrationSettings(
        name=_or(edit.name, current.name),
        column_id=_or(edit.column_id, current.column_id),
        mapping=Mapping(
            _or(edit.title_template, current.mapping.title_template),
            _or(edit.description_template, current.mapping.description_template),
            _or(edit.group_by_template, current.mapping.group_by_template),
        ),
        assignee_agent_id=(
            current.assignee_agent_id if edit.assignee is None else edit.assignee.agent_id
        ),
        on_grouped_done=_or(edit.on_grouped_done, current.on_grouped_done),
        action_rules=_or(edit.action_rules, current.action_rules),
        close_column_id=(
            current.close_column_id if edit.close_column is None else edit.close_column.column_id
        ),
        form=_edited_form(edit.form, current.form),
        email=_edited_email(edit.email, current.email),
        action_path=_or(edit.action_path, current.action_path),
    )


def _edited_form(edit: FormEdit | None, current: PublicForm | None) -> PublicForm | None:
    if edit is None:
        return current
    if current is None:
        raise NotAForm()
    return apply_form_edit(edit, current)


def _edited_email(edit: EmailEdit | None, current: EmailSettings | None) -> EmailSettings | None:
    if edit is None:
        return current
    if current is None:
        raise NotAnEmailIntegration()
    return apply_email_edit(edit, current)


def check_closing_column(settings: IntegrationSettings) -> IntegrationSettings:
    """Raises ClosingColumnIsDestination when `close` would move tasks
    into the column they start in (review of #223)."""
    if settings.close_column_id == settings.column_id:
        raise ClosingColumnIsDestination()
    return settings


def integration_changes(edit: IntegrationEdit, current: IntegrationSettings) -> tuple[str, ...]:
    """The fields the edit gives a new value, in a fixed order. Mirror
    state: a value the integration already has is no change."""
    before, after = _flat(current), _flat(apply_edit(edit, current))
    return tuple(name for name, value in after.items() if value != before[name])


def _flat(settings: IntegrationSettings) -> dict[str, object]:
    return {
        "name": settings.name,
        "column_id": settings.column_id,
        "title_template": settings.mapping.title_template,
        "description_template": settings.mapping.description_template,
        "group_by_template": settings.mapping.group_by_template,
        "assignee_agent_id": settings.assignee_agent_id,
        "on_grouped_done": settings.on_grouped_done,
        "action_path": settings.action_path,
        "action_rules": dict(settings.action_rules),
        "close_column_id": settings.close_column_id,
        "form": None if settings.form is None else form_json(settings.form),
        "email": None if settings.email is None else email_json(settings.email),
    }


def _or[T](new: T | None, old: T) -> T:
    return old if new is None else new
