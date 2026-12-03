import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.integrations.domain.deliveries import DeliveryStatus
from apps.integrations.domain.email import DEFAULT_EMAIL, email_json
from apps.integrations.domain.entities import GroupedDone, Preset, Verification
from apps.integrations.domain.grouping import DeliveryEffect
from apps.integrations.domain.public_form import DEFAULT_FORM, form_json
from apps.integrations.factories import (
    EmailIntegrationFactory,
    FormIntegrationFactory,
    IntegrationDeliveryFactory,
    IntegrationFactory,
)
from apps.integrations.models import (
    DELIVERY_EFFECTS,
    DELIVERY_STATUSES,
    GROUPED_DONE,
    PRESETS,
    VERIFICATIONS,
)

SECRET = "whsec_" + "x" * 40  # pragma: allowlist secret
TOKEN = "k7m2q9xd4r"


@pytest.mark.unit
class TestChoicesMirrorTheDomain:
    def test_presets(self) -> None:
        assert tuple(Preset) == PRESETS

    def test_verifications(self) -> None:
        assert tuple(Verification) == VERIFICATIONS

    def test_grouped_done(self) -> None:
        assert tuple(GroupedDone) == GROUPED_DONE


@pytest.mark.integration
@pytest.mark.django_db
class TestConstraints:
    def test_the_column_must_be_on_the_integrations_board(self) -> None:
        other_board_column = ColumnFactory.create()

        with (
            pytest.raises(IntegrityError, match="integration_column_is_on_its_board"),
            transaction.atomic(),
        ):
            IntegrationFactory.create(column=other_board_column, board=ColumnFactory.create().board)

    @pytest.mark.parametrize(
        ("fields", "constraint"),
        [
            ({"public_id": "abc"}, "integration_public_id_has_prefix"),
            ({"preset": "jira"}, "integration_preset_is_known"),
            ({"on_grouped_done": "keep"}, "integration_grouped_done_is_known"),
            ({"verification": "hmac"}, "integration_secret_matches_verification"),
            ({"secret": SECRET}, "integration_secret_matches_verification"),
            (
                {"verification": "token", "secret": SECRET, "secret_set_at": timezone.now()},
                "integration_secret_matches_verification",
            ),
        ],
    )
    def test_refuses_an_illegal_row(self, fields: dict[str, object], constraint: str) -> None:
        with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
            IntegrationFactory.create(**fields)

    @pytest.mark.parametrize(
        "fields",
        [
            {"verification": "hmac", "secret": SECRET},
            {"verification": "token", "token_hash": "sha256$abc"},
        ],
    )
    def test_accepts_one_credential_matching_the_verification(
        self, fields: dict[str, object]
    ) -> None:
        integration = IntegrationFactory.create(secret_set_at=timezone.now(), **fields)

        assert integration.pk is not None


@pytest.mark.integration
@pytest.mark.django_db
class TestFormConstraint:
    def test_a_form_has_its_form_and_nothing_else_needs_one(self) -> None:
        form = FormIntegrationFactory.create()
        other = IntegrationFactory.create()

        assert (form.form, other.form) == (form_json(DEFAULT_FORM), {})

    @pytest.mark.parametrize(
        "fields",
        [
            {"form": {}},
            {"verification": "hmac", "secret": SECRET, "secret_set_at": timezone.now()},
        ],
    )
    def test_a_form_has_no_secret_and_never_lacks_its_form(self, fields: dict[str, object]) -> None:
        with (
            pytest.raises(IntegrityError, match="integration_form_matches_preset"),
            transaction.atomic(),
        ):
            FormIntegrationFactory.create(**fields)

    def test_a_form_assigns_no_agent(self) -> None:
        column = ColumnFactory.create()
        agent = AgentFactory.create(board=column.board)

        with (
            pytest.raises(IntegrityError, match="integration_form_matches_preset"),
            transaction.atomic(),
        ):
            FormIntegrationFactory.create(column=column, assignee_agent=agent)

    def test_only_a_form_has_a_form(self) -> None:
        with (
            pytest.raises(IntegrityError, match="integration_form_matches_preset"),
            transaction.atomic(),
        ):
            IntegrationFactory.create(form=form_json(DEFAULT_FORM))


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailConstraint:
    def test_an_email_integration_has_its_settings_and_nothing_else_needs_them(self) -> None:
        email = EmailIntegrationFactory.create(address_token=TOKEN)
        other = IntegrationFactory.create()

        assert (email.email, other.email, other.address_token) == (
            email_json(DEFAULT_EMAIL),
            {},
            "",
        )

    @pytest.mark.parametrize(
        "fields",
        [
            {"email": {}},
            {"form": form_json(DEFAULT_FORM)},
            {"verification": "hmac", "secret": SECRET, "secret_set_at": timezone.now()},
        ],
    )
    def test_an_email_integration_has_no_secret_nor_form(self, fields: dict[str, object]) -> None:
        with pytest.raises(IntegrityError, match="integration_"), transaction.atomic():
            EmailIntegrationFactory.create(**fields)

    def test_an_email_integration_assigns_no_agent(self) -> None:
        column = ColumnFactory.create()
        agent = AgentFactory.create(board=column.board)

        with (
            pytest.raises(IntegrityError, match="integration_email_matches_preset"),
            transaction.atomic(),
        ):
            EmailIntegrationFactory.create(column=column, assignee_agent=agent)

    @pytest.mark.parametrize(
        "fields", [{"email": email_json(DEFAULT_EMAIL)}, {"address_token": TOKEN}]
    )
    def test_only_an_email_integration_has_an_address_or_email_settings(
        self, fields: dict[str, object]
    ) -> None:
        with (
            pytest.raises(IntegrityError, match="integration_email_matches_preset"),
            transaction.atomic(),
        ):
            IntegrationFactory.create(**fields)

    def test_two_integrations_never_share_an_address(self) -> None:
        EmailIntegrationFactory.create(address_token=TOKEN)

        with (
            pytest.raises(IntegrityError, match="unique_integration_address_token"),
            transaction.atomic(),
        ):
            EmailIntegrationFactory.create(address_token=TOKEN)

    def test_many_integrations_may_still_have_no_address(self) -> None:
        first, second = EmailIntegrationFactory.create_batch(2)

        assert (first.address_token, second.address_token) == ("", "")


@pytest.mark.unit
class TestDeliveryChoicesMirrorTheDomain:
    def test_statuses(self) -> None:
        assert tuple(DeliveryStatus) == DELIVERY_STATUSES

    def test_effects(self) -> None:
        assert tuple(DeliveryEffect) == DELIVERY_EFFECTS


@pytest.mark.integration
@pytest.mark.django_db
class TestDeliveryConstraints:
    @pytest.mark.parametrize(
        ("fields", "constraint"),
        [
            ({"status": "lost"}, "integration_delivery_status_is_known"),
            ({"effect": "deleted"}, "integration_delivery_effect_is_known"),
            ({"status": "rejected"}, "integration_delivery_key_unless_rejected"),
            ({"key": ""}, "integration_delivery_key_unless_rejected"),
        ],
    )
    def test_refuses_an_illegal_row(self, fields: dict[str, object], constraint: str) -> None:
        with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
            IntegrationDeliveryFactory.create(**fields)

    def test_a_key_is_unique_per_integration(self) -> None:
        first = IntegrationDeliveryFactory.create(key="req-1")

        with (
            pytest.raises(IntegrityError, match="unique_integration_delivery_key"),
            transaction.atomic(),
        ):
            IntegrationDeliveryFactory.create(integration=first.integration, key="req-1")

    def test_many_rejected_deliveries_share_the_empty_key(self) -> None:
        first = IntegrationDeliveryFactory.create(status="rejected", key="")

        IntegrationDeliveryFactory.create(integration=first.integration, status="rejected", key="")
