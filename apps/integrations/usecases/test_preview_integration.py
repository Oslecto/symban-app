import json

import pytest

from apps.boards.factories import BoardFactory
from apps.integrations.domain.entities import Preview
from apps.integrations.domain.exceptions import (
    FormMappingIsFixed,
    IntegrationNotFound,
    InvalidFormAnswers,
    InvalidSamplePayload,
    InvalidTemplate,
    NotAForm,
)
from apps.integrations.domain.public_form import DEFAULT_FORM, form_json, parse_form_edit
from apps.integrations.factories import FormIntegrationFactory, IntegrationFactory
from apps.integrations.models import Integration
from apps.integrations.usecases import preview_integration

SAMPLE = json.dumps({"title": "Disk full", "description": "on db-1", "host": {"id": "db-1"}})


@pytest.fixture
def integration(db: None) -> Integration:
    return IntegrationFactory.create(group_by_template="{host.id}")


@pytest.mark.integration
@pytest.mark.django_db
class TestPreviewIntegration:
    def test_renders_the_stored_mapping(self, integration: Integration) -> None:
        result = preview_integration.execute(integration.board.workspace_id, integration.pk, SAMPLE)

        assert result == Preview(title="Disk full", description="on db-1", group="db-1", missing=())

    def test_templates_given_replace_the_stored_ones_without_saving(
        self, integration: Integration
    ) -> None:
        result = preview_integration.execute(
            integration.board.workspace_id,
            integration.pk,
            SAMPLE,
            title_template="[{host.id}] {title}",
            description_template="{nope}",
            group_by_template="",
        )

        assert result == Preview(
            title="[db-1] Disk full", description="", group="", missing=("nope",)
        )
        stored = Integration.objects.get(pk=integration.pk)
        assert (stored.title_template, stored.group_by_template) == ("{title}", "{host.id}")

    def test_says_which_rule_the_sample_triggers(self, integration: Integration) -> None:
        Integration.objects.filter(pk=integration.pk).update(
            action_path="event", action_rules={"first_card": {"move_to": integration.column_id}}
        )
        sample = json.dumps({"title": "Ana", "event": "first_card", "host": {"id": "42"}})

        result = preview_integration.execute(integration.board.workspace_id, integration.pk, sample)

        assert result == Preview(
            title="Ana",
            description="",
            group="42",
            missing=("description",),
            action="move",
            event="first_card",
            move_to=integration.column_id,
        )

    def test_a_preset_rule_is_previewed_as_if_its_resource_matched(self) -> None:
        sentry = IntegrationFactory.create(preset="sentry", action_rules={"resolved": "close"})

        result = preview_integration.execute(
            sentry.board.workspace_id, sentry.pk, json.dumps({"action": "resolved"})
        )

        assert (result.action, result.event) == ("close", "resolved")

    def test_an_invalid_template_is_refused(self, integration: Integration) -> None:
        with pytest.raises(InvalidTemplate, match="Title template: Close every"):
            preview_integration.execute(
                integration.board.workspace_id, integration.pk, SAMPLE, title_template="{title"
            )

    def test_a_sample_that_is_not_json_is_refused(self, integration: Integration) -> None:
        with pytest.raises(InvalidSamplePayload):
            preview_integration.execute(integration.board.workspace_id, integration.pk, "{")

    def test_an_integration_of_another_workspace_reads_as_missing(
        self, integration: Integration
    ) -> None:
        with pytest.raises(IntegrationNotFound):
            preview_integration.execute(BoardFactory.create().workspace_id, integration.pk, SAMPLE)


ANSWERS = json.dumps(
    {
        "subject": "Access to reports",
        "details": "**Please** add me.",
        "email": "ana@example.com",
        "fields": {"What is it about?": "Access or account"},
    }
)


@pytest.mark.integration
@pytest.mark.django_db
class TestPreviewPublicForm:
    def test_the_answers_make_the_task_as_literal_text(self) -> None:
        form = FormIntegrationFactory.create()

        result = preview_integration.execute(form.board.workspace_id, form.pk, ANSWERS)

        assert result == Preview(
            title="Access to reports",
            description=(
                "\\*\\*Please\\*\\* add me\\.\n\nWhat is it about?: Access or account\n\n"
                "From: ana@example\\.com"
            ),
            group="",
            missing=(),
        )

    def test_a_form_edit_is_previewed_without_saving(self) -> None:
        form = FormIntegrationFactory.create()
        edit = parse_form_edit({"fields": [], "group_repeats": True})

        result = preview_integration.execute(
            form.board.workspace_id,
            form.pk,
            json.dumps({"subject": "Hi", "email": "ana@example.com"}),
            form=edit,
        )

        assert (result.description, result.group) == (
            "From: ana@example\\.com",
            "ana@example.com:Hi",
        )
        assert Integration.objects.get(pk=form.pk).form == form_json(DEFAULT_FORM)

    def test_wrong_answers_are_named(self) -> None:
        form = FormIntegrationFactory.create()

        with pytest.raises(InvalidFormAnswers) as refused:
            preview_integration.execute(form.board.workspace_id, form.pk, json.dumps({}))

        assert refused.value.errors == {
            "subject": "This field is required.",
            "email": "This field is required.",
        }

    def test_its_templates_are_not_previewed(self) -> None:
        form = FormIntegrationFactory.create()

        with pytest.raises(FormMappingIsFixed):
            preview_integration.execute(
                form.board.workspace_id, form.pk, ANSWERS, title_template="{subject}"
            )

    def test_another_preset_takes_no_form(self, integration: Integration) -> None:
        with pytest.raises(NotAForm):
            preview_integration.execute(
                integration.board.workspace_id,
                integration.pk,
                SAMPLE,
                form=parse_form_edit({"title": "Ask"}),
            )
