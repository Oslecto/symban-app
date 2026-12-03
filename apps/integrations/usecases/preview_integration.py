from dataclasses import replace

from apps.integrations.domain.entities import Mapping, Preset, Preview, preview
from apps.integrations.domain.exceptions import FormMappingIsFixed, NotAForm
from apps.integrations.domain.public_form import (
    FormEdit,
    PublicForm,
    apply_form_edit,
    form_preview,
    read_answers,
)
from apps.integrations.domain.rules import events_of, previewed_action
from apps.integrations.domain.validators import parse_sample_payload, validate_mapping
from apps.integrations.gateways import integration_gateway
from core.user_action import user_action


@user_action("preview_integration")
def execute(
    workspace_id: int,
    integration_id: int,
    sample_payload: str,
    *,
    title_template: str | None = None,
    description_template: str | None = None,
    group_by_template: str | None = None,
    form: FormEdit | None = None,
) -> Preview:
    """The task a delivery of `sample_payload` (JSON text) would make: its
    title, description and "Group by" key, the paths the sample lacks, and
    the rule it triggers (its action, action value and a move's column,
    K326.4).
    A template given replaces the stored one for this preview only, so the
    UI can show an edit before it is saved. Changes nothing.

    For a public form (K135) the sample is the answers ({subject, details,
    email, fields: {label: answer}}) and `form`, an edit of the stored form,
    previews it unsaved; its templates are fixed.

    Raises IntegrationNotFound (also another workspace's), InvalidTemplate,
    InvalidSamplePayload, NotAForm, FormMappingIsFixed, InvalidForm or
    InvalidFormAnswers.
    """
    integration = integration_gateway.get_integration(workspace_id, integration_id)
    stored_form = integration_gateway.form_of(integration)
    if stored_form is not None:
        if (title_template, description_template, group_by_template) != (None, None, None):
            raise FormMappingIsFixed()
        return _form_task(stored_form, form, parse_sample_payload(sample_payload))
    if form is not None:
        raise NotAForm()
    stored = integration_gateway.mapping_of(integration)
    mapping = Mapping(
        stored.title_template if title_template is None else title_template,
        stored.description_template if description_template is None else description_template,
        stored.group_by_template if group_by_template is None else group_by_template,
    )
    payload = parse_sample_payload(sample_payload)
    events = events_of(Preset(integration.preset), integration.action_path)
    triggered = previewed_action(events, integration_gateway.action_rules_of(integration), payload)
    return replace(
        preview(validate_mapping(mapping), payload),
        action=triggered.action.value,
        event=triggered.event,
        move_to=triggered.move_to,
    )


def _form_task(stored: PublicForm, edit: FormEdit | None, payload: object) -> Preview:
    shown = stored if edit is None else apply_form_edit(edit, stored)
    return form_preview(shown, read_answers(shown, payload))
