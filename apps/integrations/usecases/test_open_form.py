import pytest
from django.test import override_settings

from apps.integrations.domain.exceptions import FormNotFound
from apps.integrations.domain.form_sending import FormState
from apps.integrations.domain.public_form import DEFAULT_FORM, form_json, parse_form
from apps.integrations.factories import FormIntegrationFactory, IntegrationFactory
from apps.integrations.gateways import form_token_gateway
from apps.integrations.usecases import open_form


@pytest.mark.integration
@pytest.mark.django_db
class TestOpenForm:
    def test_an_open_form_comes_with_a_token_for_its_page(self) -> None:
        custom = parse_form({**form_json(DEFAULT_FORM), "title": "Ask Acme"})
        integration = FormIntegrationFactory.create(form=form_json(custom))

        opened = open_form.execute(integration.public_id)

        assert (opened.form, opened.state) == (custom, FormState.OPEN)
        assert form_token_gateway.read(opened.token, integration.public_id)

    def test_each_opening_gets_its_own_token(self) -> None:
        integration = FormIntegrationFactory.create()

        first = open_form.execute(integration.public_id).token
        second = open_form.execute(integration.public_id).token

        assert form_token_gateway.read(first, integration.public_id) != form_token_gateway.read(
            second, integration.public_id
        )

    def test_a_form_switched_off_is_closed_with_no_token(self) -> None:
        integration = FormIntegrationFactory.create(enabled=False)

        opened = open_form.execute(integration.public_id)

        assert (opened.state, opened.token) == (FormState.CLOSED, "")

    @override_settings(TURNSTILE_SECRET_KEY="")
    def test_without_the_spam_check_it_is_not_ready(self) -> None:
        integration = FormIntegrationFactory.create()

        opened = open_form.execute(integration.public_id)

        assert (opened.state, opened.token) == (FormState.NOT_READY, "")

    def test_an_unknown_link_is_not_found(self) -> None:
        with pytest.raises(FormNotFound):
            open_form.execute("ig_nothing_here")

    def test_a_webhook_integration_is_not_a_form(self) -> None:
        integration = IntegrationFactory.create()

        with pytest.raises(FormNotFound):
            open_form.execute(integration.public_id)
