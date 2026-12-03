import json
from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone
from django_q.models import OrmQ

from apps.boards.gateways import board_gateway
from apps.integrations._email_helpers import (
    ADDRESS_TOKEN,
    INBOUND_SETTINGS,
    address,
    email_event,
    svix_headers,
)
from apps.integrations.domain.deliveries import MAX_BODY_BYTES, IncomingDelivery
from apps.integrations.domain.email import DEFAULT_EMAIL, EmailSettings, email_json
from apps.integrations.domain.exceptions import (
    DeliveryNotJson,
    DeliveryTooLarge,
    EmailReceivingOff,
    InvalidInboundEmail,
    SignatureMismatch,
)
from apps.integrations.factories import EmailIntegrationFactory, IntegrationDeliveryFactory
from apps.integrations.models import Integration, IntegrationDelivery
from apps.integrations.usecases import receive_email
from apps.integrations.usecases.receive_email import EmailOutcome
from apps.workspaces.factories import a_person

ALLOWED = email_json(EmailSettings(allowed_senders=("ana@example.com",)))
MESSAGE_KEY = "111-222-333@email.example.com"


def _receive(body: bytes, headers: dict[str, str] | None = None) -> EmailOutcome:
    incoming = IncomingDelivery(
        content_type="application/json",
        content_length=len(body),
        headers=svix_headers(body) if headers is None else headers,
    )
    return receive_email.execute(incoming, lambda: body)


def _rows(integration: Integration) -> list[tuple[str, str, str, int]]:
    return list(
        IntegrationDelivery.objects.filter(integration=integration).values_list(
            "status", "key", "reason", "replays"
        )
    )


def _never_read() -> bytes:
    raise AssertionError("the body must not be read")


# Any: pytest-django's `settings` fixture (a SettingsWrapper it does not export).
@pytest.fixture(autouse=True)
def receiving_on(settings: Any) -> None:
    for name, value in INBOUND_SETTINGS.items():
        setattr(settings, name, value)


@pytest.fixture
def inbox(db: None) -> Integration:
    return EmailIntegrationFactory.create(address_token=ADDRESS_TOKEN, email=ALLOWED)


@pytest.mark.integration
@pytest.mark.django_db
class TestAccepted:
    def test_records_the_email_under_its_message_id_with_its_sender_and_subject(
        self, inbox: Integration
    ) -> None:
        outcome = _receive(email_event())

        assert outcome == EmailOutcome(accepted=1)
        delivery = IntegrationDelivery.objects.get(integration=inbox)
        assert (delivery.status, delivery.key) == ("received", MESSAGE_KEY)
        assert delivery.extracted == {
            "title": "Disk full on db-1",
            "description": "",
            "group": "",
            "action": "create",
            "event": "",
            "sender": "ana@example.com",
            "email_id": "56761188-7520-42d8-8898-ff6fc54ce618",
        }

    def test_queues_the_worker_once_committed_with_the_delivery_id(
        self, inbox: Integration, django_capture_on_commit_callbacks: Any
    ) -> None:
        with django_capture_on_commit_callbacks(execute=True):
            _receive(email_event())

        delivery = IntegrationDelivery.objects.get(integration=inbox)
        [job] = OrmQ.objects.all()
        assert (job.func(), job.task["args"]) == (
            "apps.integrations.worker.apply_email_delivery",
            (delivery.pk,),
        )

    def test_replay_queues_nothing_more(
        self, inbox: Integration, django_capture_on_commit_callbacks: Any
    ) -> None:
        with django_capture_on_commit_callbacks(execute=True):
            _receive(email_event())
            _receive(email_event(), None)

        assert OrmQ.objects.count() == 1

    def test_an_address_in_cc_or_forwarded_for_counts(self, inbox: Integration) -> None:
        body = email_event(to=["someone@example.com"], received_for=[address(slug="old-name")])

        assert _receive(body) == EmailOutcome(accepted=1)
        assert _rows(inbox) == [("received", MESSAGE_KEY, "", 0)]

    def test_one_address_twice_in_an_email_is_one_delivery(self, inbox: Integration) -> None:
        body = email_event(to=[address()], cc=[address(slug="again")])

        assert _receive(body) == EmailOutcome(accepted=1)
        assert len(_rows(inbox)) == 1

    def test_one_email_to_two_integrations_is_a_delivery_for_each(self, inbox: Integration) -> None:
        other = EmailIntegrationFactory.create(address_token="bbbbbbbbbb", email=ALLOWED)

        outcome = _receive(email_event(to=[address(), address("bbbbbbbbbb")]))

        assert outcome == EmailOutcome(accepted=2)
        assert _rows(inbox) == _rows(other) == [("received", MESSAGE_KEY, "", 0)]

    def test_an_email_without_a_message_id_is_keyed_by_resends_id(self, inbox: Integration) -> None:
        _receive(email_event(message_id=""))

        assert _rows(inbox) == [("received", "56761188-7520-42d8-8898-ff6fc54ce618", "", 0)]

    def test_replay_the_same_message_is_one_delivery(self, inbox: Integration) -> None:
        first = _receive(email_event())
        # Resend redelivers the webhook, or the sender sends the message again.
        again = _receive(email_event(email_id="another-resend-id"), None)

        assert (first, again) == (EmailOutcome(accepted=1), EmailOutcome(duplicates=1))
        assert _rows(inbox) == [("received", MESSAGE_KEY, "", 1)]

    def test_anyone_may_send_with_accept_any(self) -> None:
        anyone = email_json(EmailSettings(accept_any=True))
        inbox = EmailIntegrationFactory.create(address_token=ADDRESS_TOKEN, email=anyone)

        _receive(email_event(**{"from": "stranger@else.org"}))

        assert _rows(inbox) == [("received", MESSAGE_KEY, "", 0)]


@pytest.mark.integration
@pytest.mark.django_db
class TestRejected:
    def test_a_rejected_email_queues_nothing(self, django_capture_on_commit_callbacks: Any) -> None:
        EmailIntegrationFactory.create(address_token=ADDRESS_TOKEN)

        with django_capture_on_commit_callbacks(execute=True):
            _receive(email_event())

        assert OrmQ.objects.count() == 0

    def test_a_sender_not_allowed_is_logged_with_its_address_and_subject(
        self, inbox: Integration
    ) -> None:
        outcome = _receive(email_event(**{"from": "Mallory <mallory@evil.test>"}))

        assert outcome == EmailOutcome(rejected=1)
        delivery = IntegrationDelivery.objects.get(integration=inbox)
        assert (delivery.status, delivery.key, delivery.reason) == (
            "rejected",
            "",
            "The sender is not allowed.",
        )
        assert (delivery.extracted["sender"], delivery.extracted["title"]) == (
            "mallory@evil.test",
            "Disk full on db-1",
        )

    def test_nobody_is_allowed_until_senders_are_listed(self) -> None:
        inbox = EmailIntegrationFactory.create(
            address_token=ADDRESS_TOKEN, email=email_json(DEFAULT_EMAIL)
        )

        assert _receive(email_event()) == EmailOutcome(rejected=1)
        assert _rows(inbox) == [("rejected", "", "The sender is not allowed.", 0)]

    def test_an_integration_turned_off_takes_nothing(self) -> None:
        inbox = EmailIntegrationFactory.create(
            address_token=ADDRESS_TOKEN, email=ALLOWED, enabled=False
        )

        assert _receive(email_event()) == EmailOutcome(rejected=1)
        assert _rows(inbox) == [("rejected", "", "This integration is off.", 0)]

    def test_an_integration_of_an_archived_board_takes_nothing(self, inbox: Integration) -> None:
        board_gateway.set_archived(inbox.board_id, a_person())

        assert _receive(email_event()) == EmailOutcome(rejected=1)
        assert _rows(inbox) == [("rejected", "", "This integration is off.", 0)]
        assert Integration.objects.get(pk=inbox.pk).enabled is True

    def test_rejections_stop_being_logged_past_the_cap(self, inbox: Integration) -> None:
        IntegrationDeliveryFactory.create_batch(
            60, integration=inbox, status="rejected", key="", extracted={}
        )

        assert _receive(email_event(**{"from": "x@evil.test"})) == EmailOutcome(rejected=1)
        assert IntegrationDelivery.objects.filter(integration=inbox).count() == 60


@pytest.mark.integration
@pytest.mark.django_db
class TestNothingRecorded:
    def test_an_address_of_no_integration_is_counted_unmatched(self, inbox: Integration) -> None:
        body = email_event(to=[address("zzzzzzzzzz"), "ana@example.com"])

        assert _receive(body) == EmailOutcome(unmatched=1)
        assert IntegrationDelivery.objects.count() == 0

    def test_another_event_type_is_ignored(self, inbox: Integration) -> None:
        body = json.dumps({"type": "email.delivered", "data": {}}).encode()

        assert _receive(body) == EmailOutcome()
        assert IntegrationDelivery.objects.count() == 0

    def test_a_deleted_integrations_old_address_matches_nothing(self) -> None:
        assert _receive(email_event()) == EmailOutcome(unmatched=1)


@pytest.mark.integration
@pytest.mark.django_db
class TestRefused:
    def test_without_the_variables_receiving_is_off(
        self, inbox: Integration, settings: Any
    ) -> None:
        settings.RESEND_INBOUND_WEBHOOK_SECRET = ""
        incoming = IncomingDelivery("application/json", 10, svix_headers(b"{}"))

        with pytest.raises(EmailReceivingOff):
            receive_email.execute(incoming, _never_read)

        assert IntegrationDelivery.objects.count() == 0

    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"svix-id": "msg_1", "svix-timestamp": "1", "svix-signature": "v1,AAAA"},
            svix_headers(b"{}"),  # signs another body
            svix_headers(email_event(), at=timezone.now() - timedelta(minutes=6)),
        ],
    )
    def test_a_signature_that_does_not_match_records_nothing(
        self, inbox: Integration, headers: dict[str, str]
    ) -> None:
        with pytest.raises(SignatureMismatch):
            _receive(email_event(), headers)

        assert IntegrationDelivery.objects.count() == 0

    def test_a_body_declared_too_large_is_never_read(self, inbox: Integration) -> None:
        incoming = IncomingDelivery("application/json", MAX_BODY_BYTES + 1, {})

        with pytest.raises(DeliveryTooLarge):
            receive_email.execute(incoming, _never_read)

    def test_a_body_running_past_the_limit_is_refused(self, inbox: Integration) -> None:
        body = b"x" * (MAX_BODY_BYTES + 1)
        incoming = IncomingDelivery("application/json", None, svix_headers(body))

        with pytest.raises(DeliveryTooLarge):
            receive_email.execute(incoming, lambda: body)

    def test_a_signed_body_that_is_not_json_records_nothing(self, inbox: Integration) -> None:
        with pytest.raises(DeliveryNotJson):
            _receive(b"not json")

        assert IntegrationDelivery.objects.count() == 0

    def test_a_signed_event_of_the_wrong_shape_records_nothing(self, inbox: Integration) -> None:
        with pytest.raises(InvalidInboundEmail):
            _receive(email_event(to="not a list"))

        assert IntegrationDelivery.objects.count() == 0
