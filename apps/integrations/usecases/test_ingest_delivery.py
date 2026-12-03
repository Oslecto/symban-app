from collections.abc import Callable
from datetime import timedelta

import pytest
from django.utils import timezone
from django_q.models import OrmQ
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.integrations._delivery_helpers import (
    SECRET,
    TOKEN,
    body_of,
    on_integration,
    preset_integration,
    provider_headers,
    signature,
    signed_headers,
    token_integration,
)
from apps.integrations._payload_helpers import real_payload
from apps.integrations.domain.deliveries import (
    MAX_BODY_BYTES,
    MAX_DELIVERIES_PER_WINDOW,
    MAX_REJECTED_PER_WINDOW,
    IncomingDelivery,
    IngestOutcome,
)
from apps.integrations.domain.exceptions import (
    DeliveryNotJson,
    DeliveryRefused,
    DeliveryTooLarge,
    HookNotFound,
    HookOff,
    SignatureMismatch,
    TooManyDeliveries,
)
from apps.integrations.factories import (
    EmailIntegrationFactory,
    FormIntegrationFactory,
    IntegrationDeliveryFactory,
    IntegrationFactory,
    SignupsIntegrationFactory,
)
from apps.integrations.models import Integration, IntegrationDelivery
from apps.integrations.usecases import ingest_delivery

PAYLOAD = {"title": "Disk full", "description": "On db-1", "extra": "body-only-value"}
BODY = body_of(PAYLOAD)


def _ingest(
    integration: Integration,
    body: bytes = BODY,
    headers: dict[str, str] | None = None,
    *,
    content_type: str = "application/json",
    content_length: int | None = None,
    read: Callable[[], bytes] | None = None,
) -> IngestOutcome:
    incoming = IncomingDelivery(
        content_type=content_type,
        content_length=len(body) if content_length is None else content_length,
        headers=signed_headers(body) if headers is None else headers,
    )
    return ingest_delivery.execute(integration.public_id, incoming, read or (lambda: body))


def _rows(integration: Integration) -> list[tuple[str, str, int]]:
    return list(
        IntegrationDelivery.objects.filter(integration=integration).values_list(
            "status", "key", "replays"
        )
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestAccepted:
    def test_records_what_the_mapping_extracts_and_queues_the_worker_on_commit(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        integration = on_integration(group_by_template="{title}")

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            outcome = _ingest(integration, headers=signed_headers(BODY, "req-1"))

        assert outcome is IngestOutcome.ACCEPTED
        row = IntegrationDelivery.objects.get(integration=integration)
        assert (row.status, row.key, row.extracted) == (
            "received",
            "req-1",
            {
                "title": "Disk full",
                "description": "On db-1",
                "group": "Disk full",
                "action": "create",
                "event": "",
            },
        )
        # The body itself is never kept (ADR-002, item 4).
        assert "body-only-value" not in str(row.extracted)
        assert len(callbacks) == 1

    def test_the_job_names_the_delivery_only(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        integration = on_integration()

        with django_capture_on_commit_callbacks(execute=True):
            _ingest(integration)

        row = IntegrationDelivery.objects.get(integration=integration)
        [job] = OrmQ.objects.all()
        assert (job.func(), job.task["args"]) == (
            "apps.integrations.worker.apply_delivery",
            (row.pk,),
        )

    def test_without_a_delivery_id_the_key_is_the_body_hash(self) -> None:
        integration = on_integration()

        _ingest(integration)

        [(status, key, _)] = _rows(integration)
        assert (status, key.startswith("sha256:")) == ("received", True)

    def test_a_token_integration_takes_its_bearer_token(self) -> None:
        integration = token_integration()

        outcome = _ingest(integration, headers={"Authorization": f"Bearer {TOKEN}"})

        assert outcome is IngestOutcome.ACCEPTED
        assert _rows(integration)[0][0] == "received"

    def test_a_charset_parameter_is_still_json(self) -> None:
        integration = on_integration()

        outcome = _ingest(integration, content_type="application/json; charset=utf-8")

        assert outcome is IngestOutcome.ACCEPTED


SENTRY_BODY = body_of(real_payload("sentry_issue_created.json"))
GITHUB_BODY = body_of(real_payload("github_issues_opened.json"))
TYPEFORM_BODY = body_of(real_payload("typeform_form_response.json"))
TALLY_BODY = body_of(real_payload("tally_form_response.json"))


def _extracted(integration: Integration) -> tuple[str, dict[str, str]]:
    row = IntegrationDelivery.objects.get(integration=integration)
    return row.key, row.extracted


@pytest.mark.integration
@pytest.mark.django_db
class TestProviderPresets:
    def test_a_sentry_issue_is_keyed_by_its_request_id_and_grouped_by_the_issue(self) -> None:
        integration = preset_integration("sentry")
        headers = provider_headers(
            "sentry", SENTRY_BODY, **{"Sentry-Hook-Resource": "issue", "Request-ID": "r-77"}
        )

        outcome = _ingest(integration, SENTRY_BODY, headers)

        assert outcome is IngestOutcome.ACCEPTED
        assert _extracted(integration) == (
            "r-77",
            {
                "title": "PYTHON-Y: Error generated with event_id: "
                "495d375a-1df6-45c0-9890-34dae8e1b6a4(Priority: HIGH)",
                "description": "test-transaction-0-41e49cd3-7252-441f-8d27-63a9ad697b0a\n\n"
                "https://example-org.sentry.io/issues/1234567890/",
                "group": "1234567890",
                "action": "create",
                "event": "created",
            },
        )

    def test_a_github_issue_is_keyed_by_its_delivery_and_grouped_by_repo_and_number(
        self,
    ) -> None:
        integration = preset_integration("github_issues")
        headers = provider_headers(
            "github_issues",
            GITHUB_BODY,
            **{"X-GitHub-Event": "issues", "X-GitHub-Delivery": "72d3162e-cc78-11e3"},
        )

        _ingest(integration, GITHUB_BODY, headers)

        key, extracted = _extracted(integration)
        assert key == "72d3162e-cc78-11e3"
        assert extracted == {
            "title": "Hello-World#1: Spelling error in the README file",
            "description": "It looks like you accidently spelled 'commit' with two 't's.\n\n"
            "https://github.com/Codertocat/Hello-World/issues/1",
            "group": "Codertocat/Hello-World#1",
            "action": "create",
            "event": "opened",
        }

    def test_a_github_ping_is_accepted_and_ignored(self) -> None:
        integration = preset_integration("github_issues")
        body = body_of({"zen": "Keep it logically awesome.", "hook_id": 1})
        headers = provider_headers(
            "github_issues", body, **{"X-GitHub-Event": "ping", "X-GitHub-Delivery": "p-1"}
        )

        outcome = _ingest(integration, body, headers)

        assert outcome is IngestOutcome.ACCEPTED
        assert _extracted(integration)[1]["action"] == "ignore"

    def test_a_typeform_response_is_keyed_by_its_event_id_with_its_answers(self) -> None:
        integration = preset_integration("typeform")

        _ingest(integration, TYPEFORM_BODY, provider_headers("typeform", TYPEFORM_BODY))

        key, extracted = _extracted(integration)
        assert (key, extracted["title"], extracted["group"]) == (
            "LtWXD3crgy",
            "Webhooks example: new response",
            "",
        )
        assert extracted["description"].startswith("Thanks, {{answer_60906475}}! What's it")
        assert "What is your first name?: Laura\n" in extracted["description"]
        assert extracted["description"].endswith(
            "\n\nhttps://admin.typeform.com/form/lT4Z3j/results?responseId="
            "a3a12ec67a1365927098a606107fac15#responses"
        )

    def test_a_tally_response_is_keyed_by_its_event_id_with_its_answers(self) -> None:
        integration = preset_integration("tally")

        _ingest(integration, TALLY_BODY, provider_headers("tally", TALLY_BODY))

        key, extracted = _extracted(integration)
        assert (key, extracted["title"], extracted["action"]) == (
            "a4cb511e-d513-4fa5-baee-b815d718dfd1",
            "Webhook payload: new response",
            "create",
        )
        assert extracted["description"].startswith("utm_campaign: newsletter\nScore: 20\n")

    def test_replay_a_form_response_is_one_delivery_by_its_event_id(self) -> None:
        integration = preset_integration("typeform")
        headers = provider_headers("typeform", TYPEFORM_BODY)

        first = _ingest(integration, TYPEFORM_BODY, headers)
        second = _ingest(integration, TYPEFORM_BODY, headers)

        assert (first, second) == (IngestOutcome.ACCEPTED, IngestOutcome.DUPLICATE)
        assert _rows(integration) == [("received", "LtWXD3crgy", 1)]

    @pytest.mark.parametrize(
        ("preset", "other"),
        [("sentry", "github_issues"), ("github_issues", "sentry"), ("typeform", "tally")],
    )
    def test_another_providers_signature_is_rejected(self, preset: str, other: str) -> None:
        integration = preset_integration(preset)

        with pytest.raises(SignatureMismatch):
            _ingest(integration, TALLY_BODY, provider_headers(other, TALLY_BODY))

        assert _rows(integration) == [("rejected", "", 0)]


@pytest.mark.integration
@pytest.mark.django_db
class TestReplay:
    def test_replay_ingest_delivery_records_once_and_counts_the_replays(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        integration = on_integration()
        headers = signed_headers(BODY, "req-1")

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            first = _ingest(integration, headers=headers)
            second = _ingest(integration, headers=headers)
            third = _ingest(integration, headers=headers)

        assert (first, second, third) == (
            IngestOutcome.ACCEPTED,
            IngestOutcome.DUPLICATE,
            IngestOutcome.DUPLICATE,
        )
        assert _rows(integration) == [("received", "req-1", 2)]
        assert len(callbacks) == 1

    def test_replay_without_an_id_the_same_body_is_the_same_delivery(self) -> None:
        integration = on_integration()

        _ingest(integration)
        outcome = _ingest(integration)

        assert outcome is IngestOutcome.DUPLICATE
        assert len(_rows(integration)) == 1

    def test_another_body_without_an_id_is_another_delivery(self) -> None:
        integration = on_integration()

        _ingest(integration)
        other = body_of({"title": "CPU high"})
        outcome = _ingest(integration, other)

        assert outcome is IngestOutcome.ACCEPTED
        assert len(_rows(integration)) == 2


def _never_read() -> bytes:
    raise AssertionError("the body must not be read")


@pytest.mark.integration
@pytest.mark.django_db
class TestRefused:
    def test_an_unknown_url_is_not_found(self) -> None:
        missing = IntegrationFactory.build(public_id="ig_nobody")

        with pytest.raises(HookNotFound):
            _ingest(missing, read=_never_read)

    def test_an_email_integration_takes_no_webhook(self) -> None:
        email = EmailIntegrationFactory.create(address_token="k7m2q9xd4r")

        with pytest.raises(HookNotFound):
            _ingest(email, read=_never_read)

        assert _rows(email) == []

    def test_a_signups_integration_takes_no_webhook(self) -> None:
        signups = SignupsIntegrationFactory.create()

        with pytest.raises(HookNotFound):
            _ingest(signups, read=_never_read)

        assert _rows(signups) == []

    def test_a_public_form_takes_no_webhook(self) -> None:
        form = FormIntegrationFactory.create()

        with pytest.raises(HookNotFound):
            _ingest(form, read=_never_read)

        assert _rows(form) == []

    @pytest.mark.parametrize(
        "fields",
        [{"enabled": False}, {"verification": "", "secret": "", "secret_set_at": None}],
        ids=["off", "needs_secret"],
    )
    def test_an_integration_that_takes_nothing_is_off(self, fields: dict[str, object]) -> None:
        integration = on_integration(**fields)

        with pytest.raises(HookOff):
            _ingest(integration, read=_never_read)

        assert _rows(integration) == []

    def test_a_declared_length_over_the_limit_is_refused_before_reading(self) -> None:
        integration = on_integration()

        with pytest.raises(DeliveryTooLarge):
            _ingest(integration, content_length=MAX_BODY_BYTES + 1, read=_never_read)

        assert _rows(integration) == []

    def test_a_body_longer_than_declared_is_refused_too(self) -> None:
        integration = on_integration()
        big = b"[" + b" " * MAX_BODY_BYTES + b"]"

        with pytest.raises(DeliveryTooLarge):
            _ingest(integration, big, content_length=10)

        assert _rows(integration) == []

    def test_a_body_that_is_not_json_by_its_type_is_refused_before_reading(self) -> None:
        integration = on_integration()

        with pytest.raises(DeliveryNotJson):
            _ingest(integration, content_type="text/plain", read=_never_read)

        assert _rows(integration) == []

    def test_a_signed_body_that_is_not_json_is_logged_as_rejected(self) -> None:
        integration = on_integration()
        body = b"not json"

        with pytest.raises(DeliveryNotJson):
            _ingest(integration, body)

        assert list(
            IntegrationDelivery.objects.filter(integration=integration).values_list(
                "status", "key", "reason"
            )
        ) == [("rejected", "", "Send a JSON object or array as application/json.")]

    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"X-Symban-Signature": signature(BODY, "symh_wrong")},
            {"X-Symban-Signature": signature(b"{}")},
            {"Authorization": f"Bearer {SECRET}"},
        ],
        ids=["missing", "wrong_secret", "other_body", "bearer_on_hmac"],
    )
    def test_a_bad_signature_is_logged_as_rejected_with_our_reason(
        self, headers: dict[str, str]
    ) -> None:
        integration = on_integration()

        with pytest.raises(SignatureMismatch):
            _ingest(integration, headers=headers)

        assert list(
            IntegrationDelivery.objects.filter(integration=integration).values_list(
                "status", "key", "reason", "extracted"
            )
        ) == [("rejected", "", "Signature does not match.", {})]

    def test_a_wrong_token_is_rejected(self) -> None:
        integration = token_integration()

        with pytest.raises(SignatureMismatch):
            _ingest(integration, headers={"Authorization": "Bearer symh_wrong"})

        assert _rows(integration) == [("rejected", "", 0)]

    def test_over_sixty_accepted_deliveries_a_minute_is_too_many(self) -> None:
        integration = on_integration()
        IntegrationDeliveryFactory.create_batch(MAX_DELIVERIES_PER_WINDOW, integration=integration)

        with pytest.raises(TooManyDeliveries) as refused:
            _ingest(integration)

        assert refused.value.retry_after == 60
        assert len(_rows(integration)) == MAX_DELIVERIES_PER_WINDOW

    def test_a_flood_of_bad_signatures_never_blocks_a_signed_delivery(self) -> None:
        # Review of #222: rejected deliveries counted toward the 429, so
        # anyone holding the URL could block the real provider without the
        # secret.
        integration = on_integration()
        for _ in range(MAX_DELIVERIES_PER_WINDOW + 5):
            with pytest.raises(SignatureMismatch):
                _ingest(integration, headers={"X-Symban-Signature": "sha256=bad"})

        assert _ingest(integration) is IngestOutcome.ACCEPTED

    def test_rejected_deliveries_stop_being_logged_past_their_own_cap(self) -> None:
        integration = on_integration()
        for _ in range(MAX_REJECTED_PER_WINDOW + 5):
            with pytest.raises(SignatureMismatch):
                _ingest(integration, headers={"X-Symban-Signature": "sha256=bad"})

        statuses = [status for status, _, _ in _rows(integration)]
        assert statuses == ["rejected"] * MAX_REJECTED_PER_WINDOW

    def test_a_bad_signature_is_refused_even_past_the_rate_limit(self) -> None:
        # The signature comes first: an unauthenticated sender learns
        # nothing about the integration's traffic from a 429.
        integration = on_integration()
        IntegrationDeliveryFactory.create_batch(MAX_DELIVERIES_PER_WINDOW, integration=integration)

        with pytest.raises(SignatureMismatch):
            _ingest(integration, headers={"X-Symban-Signature": "sha256=bad"})

    def test_deliveries_older_than_a_minute_do_not_count(self) -> None:
        integration = on_integration()
        IntegrationDeliveryFactory.create_batch(
            MAX_DELIVERIES_PER_WINDOW,
            integration=integration,
            created_at=timezone.now() - timedelta(minutes=2),
        )

        assert _ingest(integration) is IngestOutcome.ACCEPTED

    def test_every_refusal_says_why_in_our_words(self) -> None:
        # The endpoint answers with the message: never text from the request.
        for refusal in (
            HookNotFound(),
            HookOff(),
            DeliveryTooLarge(),
            DeliveryNotJson(),
            TooManyDeliveries(60),
            SignatureMismatch(),
        ):
            assert isinstance(refusal, DeliveryRefused)
            assert str(refusal)
