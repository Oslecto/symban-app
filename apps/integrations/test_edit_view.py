"""Editing an integration from its page (K153): rename it in the header,
whatever its preset, see that its board and kind are fixed, and change a
webhook's destination column in its Rules tab. Thin views over
update_integration, the MCP tool's use case: same rules, same errors.
"""

import re
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from apps.boards.factories import ColumnFactory
from apps.integrations._delivery_helpers import preset_integration
from apps.integrations.domain.entities import Preset
from apps.integrations.factories import (
    EmailIntegrationFactory,
    FormIntegrationFactory,
    IntegrationFactory,
)
from apps.integrations.models import Integration
from apps.workspaces.factories import MembershipFactory

TOKEN = "k153tok3n"


def _member_of(integration: Integration, **client_options: Any) -> Client:
    client = Client(**client_options)
    client.force_login(MembershipFactory.create(workspace=integration.board.workspace).user)
    return client


def _detail(integration: Integration, query: str = "") -> str:
    return reverse("integrations:detail", args=[integration.board_id, integration.pk]) + query


def _rename(client: Client, integration: Integration, name: str, tab: str = "") -> Any:
    return client.post(
        reverse("integrations:rename", args=[integration.pk]), {"name": name, "tab": tab}
    )


def _text(response: Any) -> str:
    return response.content.decode()


def _of(preset: str) -> Integration:
    if preset == Preset.FORM:
        return FormIntegrationFactory.create(name="Old name")
    if preset == Preset.EMAIL:
        return EmailIntegrationFactory.create(name="Old name")
    return preset_integration(preset, name="Old name")


@pytest.mark.integration
@pytest.mark.django_db
class TestRename:
    @pytest.mark.parametrize("preset", [p.value for p in Preset])
    def test_renames_any_preset_and_comes_back_to_its_tab(self, preset: str) -> None:
        integration = _of(preset)
        client = _member_of(integration)

        response = _rename(client, integration, "  New   name ", tab="deliveries")

        assert response.status_code == 302
        assert response["Location"] == _detail(integration, "?tab=deliveries")
        integration.refresh_from_db()
        assert integration.name == "New name"
        assert "Integration renamed." in _text(client.get(response["Location"]))

    def test_an_unknown_tab_comes_back_to_the_first_one(self) -> None:
        integration = EmailIntegrationFactory.create()

        response = _rename(_member_of(integration), integration, "Inbox", tab="connect")

        assert response["Location"] == _detail(integration, "?tab=address")

    def test_a_blank_name_comes_back_open_with_the_error(self) -> None:
        integration = IntegrationFactory.create(name="Alerts")

        response = _rename(_member_of(integration), integration, "   ", tab="rules")

        assert response.status_code == 422
        text = _text(response)
        assert 'id="integration-rename-error" role="alert"' in text
        assert "Integration name is required." in text
        assert 'aria-invalid="true"' in text
        assert re.search(r'<form id="integration-rename"[^>]*>', text)
        assert not re.search(r'<form id="integration-rename"[^>]*hidden', text)
        assert 'aria-current="page">Rules' in text
        integration.refresh_from_db()
        assert integration.name == "Alerts"

    def test_a_name_taken_on_the_board_in_any_case_is_refused(self) -> None:
        integration = IntegrationFactory.create(name="Alerts")
        IntegrationFactory.create(column=integration.column, name="Sentry prod")

        response = _rename(_member_of(integration), integration, "SENTRY PROD")

        assert response.status_code == 422
        text = _text(response)
        assert "An integration with this name already exists on this board." in text
        assert 'value="SENTRY PROD"' in text
        integration.refresh_from_db()
        assert integration.name == "Alerts"

    def test_the_same_name_on_another_board_is_fine(self) -> None:
        integration = IntegrationFactory.create(name="Alerts")
        IntegrationFactory.create(name="Sentry prod")

        response = _rename(_member_of(integration), integration, "Sentry prod")

        assert response.status_code == 302
        integration.refresh_from_db()
        assert integration.name == "Sentry prod"

    def test_a_name_over_40_characters_is_refused(self) -> None:
        integration = IntegrationFactory.create(name="Alerts")

        response = _rename(_member_of(integration), integration, "x" * 41)

        assert response.status_code == 422
        assert "at most 40 characters" in _text(response)
        integration.refresh_from_db()
        assert integration.name == "Alerts"

    def test_the_current_name_changes_nothing_and_says_nothing(self) -> None:
        integration = IntegrationFactory.create(name="Alerts")
        client = _member_of(integration)

        response = _rename(client, integration, "Alerts")

        assert response.status_code == 302
        assert "Integration renamed." not in _text(client.get(response["Location"]))

    def test_another_workspaces_integration_is_404(self) -> None:
        integration = IntegrationFactory.create(name="Alerts")
        stranger = _member_of(IntegrationFactory.create())

        response = _rename(stranger, integration, "Mine now")

        assert response.status_code == 404
        integration.refresh_from_db()
        assert integration.name == "Alerts"

    def test_needs_the_csrf_token(self) -> None:
        integration = IntegrationFactory.create(name="Alerts")

        response = _rename(_member_of(integration, enforce_csrf_checks=True), integration, "X")

        assert response.status_code == 403
        integration.refresh_from_db()
        assert integration.name == "Alerts"

    def test_only_post(self) -> None:
        integration = IntegrationFactory.create()

        response = _member_of(integration).get(
            reverse("integrations:rename", args=[integration.pk])
        )

        assert response.status_code == 405


@pytest.mark.integration
@pytest.mark.django_db
class TestHeader:
    def test_the_rename_form_is_hidden_and_opens_without_js(self) -> None:
        integration = IntegrationFactory.create(name="Alerts")
        client = _member_of(integration)

        closed = _text(client.get(_detail(integration, "?tab=rules")))
        opened = _text(client.get(_detail(integration, "?tab=rules&rename")))

        assert re.search(r'<form id="integration-rename"[^>]*hidden', closed)
        assert 'href="' + _detail(integration, "?tab=rules&amp;rename") + '"' in closed
        assert not re.search(r'<form id="integration-rename"[^>]*hidden', opened)
        assert 'maxlength="40"' in opened
        assert 'name="tab" value="rules"' in opened
        assert "old entries included" in opened

    def test_board_and_kind_are_shown_as_fixed_with_why(self) -> None:
        integration = EmailIntegrationFactory.create()

        text = _text(_member_of(integration).get(_detail(integration)))

        assert f"Board <strong>{integration.board.name}</strong>" in text
        assert "Kind <strong>Email</strong>" in text
        assert "Why fixed?" in text
        assert "create a new integration and turn this one off" in text


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailAddressAfterRename:
    def test_the_address_tab_says_an_earlier_name_keeps_working(self) -> None:
        integration = EmailIntegrationFactory.create(name="Inbox", address_token=TOKEN)

        text = _text(_member_of(integration).get(_detail(integration, "?tab=address")))

        assert "an address with an earlier name of this integration keeps working" in text
        assert "?tab=address&confirm=change" in text

    def test_renaming_an_email_with_an_address_says_how_it_reads_now(self) -> None:
        integration = EmailIntegrationFactory.create(name="Inbox", address_token=TOKEN)
        client = _member_of(integration)

        response = _rename(client, integration, "Support desk", tab="address")
        page = _text(client.get(response["Location"]))

        assert "Its address now starts with support-desk-; the one starting with inbox-" in page
        assert f"support-desk-{TOKEN}@" in page
        assert response.cookies["messages"].value.count(TOKEN) == 0
        integration.refresh_from_db()
        assert integration.address_token == TOKEN

    def test_renaming_an_email_without_an_address_only_renames(self) -> None:
        integration = EmailIntegrationFactory.create(name="Inbox")
        client = _member_of(integration)

        response = _rename(client, integration, "Support desk", tab="address")
        page = _text(client.get(response["Location"]))

        assert "Integration renamed." in page
        assert "old name" not in page


@pytest.mark.integration
@pytest.mark.django_db
class TestWebhookDestination:
    @pytest.mark.parametrize(
        "preset", ["sentry", "github_issues", "typeform", "tally", "generic_json"]
    )
    def test_the_rules_tab_changes_where_new_tasks_go(self, preset: str) -> None:
        integration = preset_integration(preset)
        review = ColumnFactory.create(board=integration.board, name="Review")
        client = _member_of(integration)

        page = _text(client.get(_detail(integration, "?tab=rules")))
        response = client.post(
            reverse("integrations:rules", args=[integration.pk]),
            {
                **{f"rule:{event}": action for event, action in integration.action_rules.items()},
                "column_id": review.pk,
                "on_grouped_done": "reopen",
            },
        )

        assert '<label for="rules-column"' in page
        assert "New tasks go to" in page
        assert response.status_code == 302
        integration.refresh_from_db()
        assert integration.column_id == review.pk

    def test_a_column_of_another_board_is_refused(self) -> None:
        integration = preset_integration("generic_json")
        before = integration.column_id
        elsewhere = ColumnFactory.create()

        response = _member_of(integration).post(
            reverse("integrations:rules", args=[integration.pk]),
            {"column_id": elsewhere.pk, "on_grouped_done": "reopen"},
        )

        assert response.status_code == 422
        assert 'role="alert"' in _text(response)
        integration.refresh_from_db()
        assert integration.column_id == before

    def test_without_a_column_nothing_is_saved(self) -> None:
        integration = preset_integration("generic_json")

        response = _member_of(integration).post(
            reverse("integrations:rules", args=[integration.pk]), {"on_grouped_done": "new"}
        )

        assert response.status_code == 422
        integration.refresh_from_db()
        assert integration.on_grouped_done == "reopen"
