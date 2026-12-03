from dataclasses import replace
from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.utils import timezone

from apps.boards.factories import BoardFactory, ColumnFactory
from apps.integrations.domain.edits import IntegrationSettings
from apps.integrations.domain.email import DEFAULT_EMAIL, EmailSettings, ReplyMode, email_json
from apps.integrations.domain.entities import PRESET_MAPPINGS, GroupedDone, Mapping, Preset
from apps.integrations.domain.exceptions import IntegrationNameAlreadyTaken, IntegrationNotFound
from apps.integrations.domain.rules import Action
from apps.integrations.factories import (
    EmailIntegrationFactory,
    IntegrationDeliveryFactory,
    IntegrationFactory,
)
from apps.integrations.gateways import integration_gateway
from apps.integrations.models import Integration

MAPPING = Mapping("{title}", "{description}", "")


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateIntegration:
    def test_stores_the_given_values(self) -> None:
        column = ColumnFactory.create()

        created = integration_gateway.create_integration(
            board_id=column.board_id,
            column_id=column.pk,
            name="Sentry",
            preset=Preset.GENERIC_JSON,
            public_id="ig_abc",
            mapping=Mapping("{t}", "{d}", "{g}"),
            action_rules={"resolved": Action.CLOSE},
        )

        row = Integration.objects.get(pk=created.pk)
        assert (row.board_id, row.column_id, row.name, row.preset, row.public_id) == (
            column.board_id,
            column.pk,
            "Sentry",
            "generic_json",
            "ig_abc",
        )
        assert (row.title_template, row.description_template, row.group_by_template) == (
            "{t}",
            "{d}",
            "{g}",
        )
        assert (row.enabled, row.verification, row.on_grouped_done) == (True, "", "reopen")
        assert (row.action_rules, row.close_column_id) == ({"resolved": "close"}, None)

    def test_a_name_taken_on_the_board_ignoring_case_is_a_domain_error(self) -> None:
        existing = IntegrationFactory.create(name="Sentry")

        with pytest.raises(IntegrationNameAlreadyTaken):
            integration_gateway.create_integration(
                board_id=existing.board_id,
                column_id=existing.column_id,
                name="SENTRY",
                preset=Preset.GENERIC_JSON,
                public_id="ig_other",
                mapping=MAPPING,
                action_rules={},
            )

    def test_another_integrity_error_propagates(self) -> None:
        existing = IntegrationFactory.create()

        with pytest.raises(IntegrityError, match="public_id"):
            integration_gateway.create_integration(
                board_id=existing.board_id,
                column_id=existing.column_id,
                name="Another",
                preset=Preset.GENERIC_JSON,
                public_id=existing.public_id,
                mapping=MAPPING,
                action_rules={},
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateIntegration:
    def test_stores_every_setting(self) -> None:
        integration = IntegrationFactory.create()
        column = ColumnFactory.create(board=integration.board)
        settings = IntegrationSettings(
            name="Renamed",
            column_id=column.pk,
            mapping=Mapping("{a}", "{b}", "{c}"),
            assignee_agent_id=None,
            on_grouped_done=GroupedDone.NEW,
            action_rules={"opened": Action.CREATE, "closed": Action.IGNORE},
            close_column_id=column.pk,
        )

        integration_gateway.update_integration(integration.pk, settings)

        integration.refresh_from_db()
        assert integration_gateway.settings_of(integration) == settings
        assert integration.action_rules == {"opened": "create", "closed": "ignore"}

    def test_removing_the_closing_column_falls_back_to_the_last_one(self) -> None:
        integration = IntegrationFactory.create()
        column = ColumnFactory.create(board=integration.board)
        Integration.objects.filter(pk=integration.pk).update(close_column=column)

        column.delete()

        integration.refresh_from_db()
        assert integration.close_column_id is None

    def test_a_taken_name_is_a_domain_error(self) -> None:
        integration = IntegrationFactory.create()
        IntegrationFactory.create(column=integration.column, name="Taken")
        settings = integration_gateway.settings_of(integration)

        with pytest.raises(IntegrationNameAlreadyTaken):
            integration_gateway.update_integration(
                integration.pk, IntegrationSettings(**{**settings.__dict__, "name": "taken"})
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestLookups:
    def test_get_and_lock_find_an_integration_of_the_workspace(self) -> None:
        integration = IntegrationFactory.create()
        workspace_id = integration.board.workspace_id

        assert integration_gateway.get_integration(workspace_id, integration.pk) == integration
        assert integration_gateway.lock_integration(workspace_id, integration.pk) == integration

    def test_one_of_another_workspace_reads_as_missing(self) -> None:
        integration = IntegrationFactory.create()
        other_workspace_id = BoardFactory.create().workspace_id

        with pytest.raises(IntegrationNotFound, match=f"integration_id {integration.pk} is not"):
            integration_gateway.get_integration(other_workspace_id, integration.pk)
        with pytest.raises(IntegrationNotFound):
            integration_gateway.lock_integration(other_workspace_id, integration.pk)

    def test_list_filters_by_workspace_and_board(self) -> None:
        first = IntegrationFactory.create(name="b")
        second = IntegrationFactory.create(column=first.column, name="A")
        other_board = ColumnFactory.create(board__workspace=first.board.workspace)
        third = IntegrationFactory.create(column=other_board)
        IntegrationFactory.create()
        workspace_id = first.board.workspace_id

        assert integration_gateway.list_integrations(workspace_id, first.board_id) == [
            second,
            first,
        ]
        assert set(integration_gateway.list_integrations(workspace_id)) == {first, second, third}

    def test_list_carries_each_integrations_last_delivery_time(self) -> None:
        quiet = IntegrationFactory.create(name="a")
        busy = IntegrationFactory.create(column=quiet.column, name="b")
        newest = timezone.now()
        IntegrationDeliveryFactory.create(integration=busy, created_at=newest - timedelta(hours=1))
        IntegrationDeliveryFactory.create(integration=busy, created_at=newest)

        listed = integration_gateway.list_integrations(quiet.board.workspace_id)

        # last_delivery_at is the gateway's annotation, unknown to the model's type.
        times = [(i.pk, i.last_delivery_at) for i in listed]  # type: ignore[attr-defined]
        assert times == [(quiet.pk, None), (busy.pk, newest)]

    def test_set_enabled(self) -> None:
        integration = IntegrationFactory.create()

        integration_gateway.set_enabled(integration.pk, False)

        integration.refresh_from_db()
        assert integration.enabled is False


@pytest.mark.integration
@pytest.mark.django_db
class TestColumnIntegrations:
    def test_count_and_move_a_columns_integrations(self) -> None:
        integration = IntegrationFactory.create()
        IntegrationFactory.create(column=integration.column)
        target = ColumnFactory.create(board=integration.board)

        assert integration_gateway.count_column_integrations(integration.column_id) == 2
        integration_gateway.move_column_integrations(integration.column_id, target.pk)

        assert integration_gateway.count_column_integrations(integration.column_id) == 0
        assert integration_gateway.count_column_integrations(target.pk) == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestDeliveryLookups:
    def test_find_by_public_id(self) -> None:
        integration = IntegrationFactory.create(public_id="ig_findme")

        assert integration_gateway.find_by_public_id("ig_findme") == integration
        assert integration_gateway.find_by_public_id("ig_nobody") is None

    def test_lock_for_delivery_loads_the_board(self) -> None:
        integration = IntegrationFactory.create()

        locked = integration_gateway.lock_for_delivery(integration.pk)

        assert (locked.pk, locked.board.workspace_id) == (
            integration.pk,
            integration.board.workspace_id,
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestSecrets:
    def test_an_hmac_secret_replaces_a_token(self) -> None:
        integration = IntegrationFactory.create()
        at = timezone.now()
        integration_gateway.set_token_hash(integration.pk, "hash", at)

        integration_gateway.set_hmac_secret(integration.pk, "symh_key", at)

        row = Integration.objects.get(pk=integration.pk)
        assert (row.verification, row.secret, row.token_hash, row.secret_set_at) == (
            "hmac",
            "symh_key",
            "",
            at,
        )

    def test_a_token_hash_replaces_an_hmac_secret(self) -> None:
        integration = IntegrationFactory.create()
        at = timezone.now()
        integration_gateway.set_hmac_secret(integration.pk, "symh_key", at)

        integration_gateway.set_token_hash(integration.pk, "hash", at)

        row = Integration.objects.get(pk=integration.pk)
        assert (row.verification, row.secret, row.token_hash) == ("token", "", "hash")


@pytest.mark.integration
@pytest.mark.django_db
class TestEmail:
    def test_creates_an_email_integration_with_its_settings_and_no_address(self) -> None:
        column = ColumnFactory.create()

        created = integration_gateway.create_integration(
            board_id=column.board_id,
            column_id=column.pk,
            name="Alerts",
            preset=Preset.EMAIL,
            public_id="ig_mail",
            mapping=PRESET_MAPPINGS[Preset.EMAIL],
            action_rules={},
            email=DEFAULT_EMAIL,
        )

        row = Integration.objects.get(pk=created.pk)
        assert (row.email, row.address_token) == (email_json(DEFAULT_EMAIL), "")
        assert integration_gateway.settings_of(row).email == DEFAULT_EMAIL

    def test_update_stores_the_email_settings(self) -> None:
        integration = EmailIntegrationFactory.create()
        settings = replace(
            integration_gateway.settings_of(integration),
            email=EmailSettings(("@corp.io",), False, ReplyMode.NEW, False),
        )

        integration_gateway.update_integration(integration.pk, settings)

        integration.refresh_from_db()
        assert integration_gateway.email_of(integration) == settings.email

    def test_another_preset_has_no_email_settings(self) -> None:
        assert integration_gateway.email_of(IntegrationFactory.create()) is None

    def test_set_address_token_replaces_the_address(self) -> None:
        integration = EmailIntegrationFactory.create(address_token="aaaaaaaaaa")

        integration_gateway.set_address_token(integration.pk, "bbbbbbbbbb")

        integration.refresh_from_db()
        assert integration.address_token == "bbbbbbbbbb"

    def test_finds_the_email_integrations_of_the_given_tokens(self) -> None:
        first = EmailIntegrationFactory.create(address_token="aaaaaaaaaa")
        second = EmailIntegrationFactory.create(address_token="bbbbbbbbbb")
        EmailIntegrationFactory.create(address_token="cccccccccc")
        EmailIntegrationFactory.create()

        found = integration_gateway.find_by_address_tokens(["bbbbbbbbbb", "aaaaaaaaaa", "zz"])

        assert sorted(i.pk for i in found) == sorted([first.pk, second.pk])

    def test_finds_nothing_for_no_tokens(self) -> None:
        EmailIntegrationFactory.create()

        assert integration_gateway.find_by_address_tokens([]) == []
