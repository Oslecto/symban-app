import logging

import pytest

from apps.integrations import worker
from apps.integrations._delivery_helpers import on_integration
from apps.integrations.domain.email import EmailSettings, email_json
from apps.integrations.domain.email_content import InboundEmail
from apps.integrations.factories import EmailIntegrationFactory, IntegrationDeliveryFactory
from apps.integrations.gateways import inbound_email_gateway
from apps.integrations.models import IntegrationDelivery
from apps.tasks.models import Task


@pytest.mark.integration
@pytest.mark.django_db
class TestApplyDelivery:
    def test_replay_of_the_job_creates_one_task(self) -> None:
        delivery = IntegrationDeliveryFactory.create(integration=on_integration())

        worker.apply_delivery(delivery.pk)
        worker.apply_delivery(delivery.pk)

        assert Task.objects.filter(board=delivery.integration.board).count() == 1
        assert IntegrationDelivery.objects.get(pk=delivery.pk).status == "applied"

    def test_a_delivery_that_is_gone_is_discarded_with_a_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        delivery = IntegrationDeliveryFactory.create()
        delivery.delete()

        with caplog.at_level(logging.WARNING, logger="apps.integrations.worker"):
            worker.apply_delivery(delivery.pk)

        assert caplog.messages == [
            f"apply_delivery: delivery {delivery.pk} not found; job discarded."
        ]


@pytest.mark.integration
@pytest.mark.django_db
class TestApplyEmailDelivery:
    def test_replay_of_the_job_creates_one_task_and_reads_the_email_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reads: list[str] = []

        def get_email(email_id: str) -> InboundEmail:
            reads.append(email_id)
            return InboundEmail(
                sender="ana@example.com",
                subject="Disk full",
                text="98%",
                reply_text="98%",
                message_key="m1@x.com",
                thread_keys=(),
                authenticated=True,
                attachments=(),
            )

        monkeypatch.setattr(inbound_email_gateway, "get_email", get_email)
        inbox = EmailIntegrationFactory.create(
            email=email_json(EmailSettings(allowed_senders=("ana@example.com",)))
        )
        delivery = IntegrationDeliveryFactory.create(
            integration=inbox,
            extracted={"title": "", "description": "", "group": "", "email_id": "em-1"},
        )

        worker.apply_email_delivery(delivery.pk)
        worker.apply_email_delivery(delivery.pk)

        assert list(Task.objects.filter(board=inbox.board).values_list("title", flat=True)) == [
            "Disk full"
        ]
        assert reads == ["em-1"]
        assert IntegrationDelivery.objects.get(pk=delivery.pk).status == "applied"

    def test_a_delivery_that_is_gone_is_discarded_with_a_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        delivery = IntegrationDeliveryFactory.create()
        delivery.delete()

        with caplog.at_level(logging.WARNING, logger="apps.integrations.worker"):
            worker.apply_email_delivery(delivery.pk)

        assert caplog.messages == [
            f"apply_email_delivery: delivery {delivery.pk} not found; job discarded."
        ]


@pytest.mark.integration
@pytest.mark.django_db
def test_the_daily_sweep_logs_how_many_it_deleted(caplog: pytest.LogCaptureFixture) -> None:
    IntegrationDeliveryFactory.create(status="rejected", key="")

    with caplog.at_level(logging.INFO, logger="apps.integrations.worker"):
        worker.sweep_deliveries()

    assert caplog.messages == ["sweep_deliveries: deleted 0 integration deliveries."]
