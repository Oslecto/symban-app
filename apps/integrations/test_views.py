import logging
import re
from typing import Any

import django
import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.boards.gateways import board_gateway
from apps.integrations import worker
from apps.integrations._delivery_helpers import (
    SECRET,
    body_of,
    on_integration,
    preset_integration,
    provider_headers,
    signature,
    signed_headers,
)
from apps.integrations._email_helpers import (
    ADDRESS_TOKEN,
    INBOUND_SETTINGS,
    address,
    email_event,
    svix_headers,
)
from apps.integrations._payload_helpers import real_payload
from apps.integrations.domain.deliveries import MAX_BODY_BYTES, MAX_DELIVERIES_PER_WINDOW
from apps.integrations.domain.email import EmailSettings, email_json, is_address_token
from apps.integrations.factories import (
    EmailIntegrationFactory,
    IntegrationDeliveryFactory,
    IntegrationFactory,
    SignupsIntegrationFactory,
)
from apps.integrations.gateways import delivery_gateway
from apps.integrations.models import Integration, IntegrationDelivery
from apps.integrations.usecases import create_integration
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Task
from apps.workspaces.factories import MembershipFactory, a_person
from core._sentry_helpers import asgi_request, recording_sentry

BODY = body_of({"title": "Disk full", "description": "On db-1"})


def _post(
    integration: Integration | str,
    body: bytes = BODY,
    headers: dict[str, str] | None = None,
    content_type: str = "application/json",
) -> Any:
    public_id = integration if isinstance(integration, str) else integration.public_id
    # A provider has no session and no CSRF cookie: the check stays on.
    client = Client(enforce_csrf_checks=True)
    return client.post(
        reverse("integrations:hook", args=[public_id]),
        body,
        content_type=content_type,
        headers=signed_headers(body) if headers is None else headers,
    )


def _effects(integration: Integration) -> tuple[int, list[str]]:
    tasks = Task.objects.filter(board=integration.board).count()
    statuses = list(
        IntegrationDelivery.objects.filter(integration=integration).values_list("status", flat=True)
    )
    return tasks, statuses


@pytest.mark.integration
@pytest.mark.django_db
class TestAccepted:
    def test_a_signed_delivery_is_accepted_and_the_worker_creates_the_task(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        integration = on_integration()

        with django_capture_on_commit_callbacks(execute=False):
            response = _post(integration, headers=signed_headers(BODY, "req-1"))

        assert (response.status_code, response.json()) == (202, {"status": "accepted"})
        delivery = IntegrationDelivery.objects.get(integration=integration)
        worker.apply_delivery(delivery.pk)
        [task] = Task.objects.filter(board=integration.board)
        assert task.title == "Disk full"

    def test_replay_the_same_delivery_is_a_duplicate_with_no_effect(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        integration = on_integration()
        headers = signed_headers(BODY, "req-1")

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            first = _post(integration, headers=headers)
            second = _post(integration, headers=headers)
        [delivery] = IntegrationDelivery.objects.filter(integration=integration)
        worker.apply_delivery(delivery.pk)
        third = _post(integration, headers=headers)

        assert [r.status_code for r in (first, second, third)] == [202, 200, 200]
        assert second.json() == {"status": "duplicate"}
        assert len(callbacks) == 1
        assert _effects(integration) == (1, ["applied"])
        assert IntegrationDelivery.objects.get(pk=delivery.pk).replays == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestRefused:
    def test_an_unknown_url_is_404(self) -> None:
        response = _post("ig_nobody")

        assert (response.status_code, response.json()) == (
            404,
            {"error": "No integration at this URL."},
        )

    def test_an_integration_that_is_off_is_410(self) -> None:
        integration = on_integration(enabled=False)

        response = _post(integration)

        assert response.status_code == 410
        assert _effects(integration) == (0, [])

    def test_an_integration_on_an_archived_board_is_410_and_stays_enabled(self) -> None:
        # K157.3: off while the board is archived, without touching `enabled`.
        integration = on_integration()
        board_gateway.set_archived(integration.board_id, a_person())

        response = _post(integration)

        assert response.status_code == 410
        assert _effects(integration) == (0, [])
        assert Integration.objects.get(pk=integration.pk).enabled is True

    def test_an_integration_without_a_secret_is_410(self) -> None:
        integration = on_integration(verification="", secret="", secret_set_at=None)

        assert _post(integration).status_code == 410
        assert _effects(integration) == (0, [])

    def test_a_body_over_256_kb_is_413(self) -> None:
        integration = on_integration()
        big = b'{"title": "' + b"x" * MAX_BODY_BYTES + b'"}'

        response = _post(integration, big)

        assert (response.status_code, response.json()) == (
            413,
            {"error": "The body must be at most 256 KB."},
        )
        assert _effects(integration) == (0, [])

    def test_a_body_that_is_not_json_is_415(self) -> None:
        integration = on_integration()

        response = _post(
            integration, b"title=Disk", content_type="application/x-www-form-urlencoded"
        )

        assert response.status_code == 415
        assert _effects(integration) == (0, [])

    def test_too_many_deliveries_is_429_with_retry_after(self) -> None:
        integration = on_integration()
        IntegrationDeliveryFactory.create_batch(
            MAX_DELIVERIES_PER_WINDOW, integration=integration, created_at=timezone.now()
        )

        response = _post(integration)

        assert (response.status_code, response["Retry-After"]) == (429, "60")
        assert _effects(integration) == (0, ["received"] * MAX_DELIVERIES_PER_WINDOW)

    def test_a_flood_of_bad_signatures_still_lets_a_signed_delivery_in(self) -> None:
        integration = on_integration()
        forged = {"X-Symban-Signature": "sha256=bad"}

        refused = [_post(integration, headers=forged).status_code for _ in range(65)]
        signed = _post(integration)

        assert set(refused) == {401}
        assert signed.status_code == 202

    def test_a_bad_signature_is_401_and_logged_as_rejected(self) -> None:
        integration = on_integration()

        response = _post(integration, headers={"X-Symban-Signature": signature(BODY, "symh_wrong")})

        assert (response.status_code, response.json()) == (
            401,
            {"error": "Signature does not match."},
        )
        assert _effects(integration) == (0, ["rejected"])

    def test_only_post(self) -> None:
        integration = on_integration()

        response = Client().get(reverse("integrations:hook", args=[integration.public_id]))

        assert response.status_code == 405
        assert _effects(integration) == (0, [])


# What a delivery carries that must never reach a log line or Sentry
# (ADR-002, item 4): the secret, a signature and the body's content.
BODY_MARKER = "body-content-7f3a"
LEAKY_BODY = body_of({"title": "Disk full", "description": BODY_MARKER})
WRONG_SECRET = "symh_" + "w" * 43  # pragma: allowlist secret


def _hook_path(integration: Integration) -> str:
    return reverse("integrations:hook", args=[integration.public_id])


def _logged(caplog: pytest.LogCaptureFixture) -> str:
    """Every record's message, arguments and exception text."""
    return "\n".join(
        f"{record.getMessage()} {record.args!r} {record.exc_text or ''}"
        for record in caplog.records
    )


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestNothingSecretLeaks:
    @pytest.fixture(autouse=True)
    def _testserver_allowed(self, settings: Any) -> None:
        settings.ALLOWED_HOSTS = ["testserver"]

    def test_no_secret_signature_or_body_in_logs_or_sentry(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        integration = on_integration()
        good = signature(LEAKY_BODY)
        bad = signature(LEAKY_BODY, WRONG_SECRET)
        # get_asgi_application() runs django.setup(), which re-applies
        # settings.LOGGING and would drop the capture's handler. Django is
        # set up already.
        monkeypatch.setattr(django, "setup", lambda *args, **kwargs: None)
        caplog.set_level(logging.DEBUG)
        # django.request does not propagate to the root (settings LOGGING):
        # hear it too, at every level.
        caplog.set_level(logging.DEBUG, logger="django.request")
        monkeypatch.setattr(logging.getLogger("django.request"), "handlers", [caplog.handler])

        with recording_sentry() as sentry_events:
            rejected = asgi_request(
                "POST",
                _hook_path(integration),
                body=LEAKY_BODY,
                content_type="application/json",
                x_symban_signature=bad,
            )
            accepted = asgi_request(
                "POST",
                _hook_path(integration),
                body=LEAKY_BODY,
                content_type="application/json",
                x_symban_signature=good,
                x_request_id="req-1",
            )
            delivery = IntegrationDelivery.objects.get(integration=integration, key="req-1")
            worker.apply_delivery(delivery.pk)
            # A crash while taking a delivery: Sentry gets the event, still
            # without the body, the signature header or the secret.
            monkeypatch.setattr(delivery_gateway, "insert_received", _crash)
            crashed = asgi_request(
                "POST",
                _hook_path(integration),
                body=LEAKY_BODY,
                content_type="application/json",
                x_symban_signature=good,
                x_request_id="req-2",
            )
            events = sentry_events()

        assert (rejected, accepted, crashed) == (401, 202, 500)
        [event] = events
        # The allowlist only: the signature and request-id headers are gone.
        assert event["request"]["headers"] == {
            "host": "testserver",
            "content-type": "application/json",
        }
        assert "data" not in event["request"]
        logged = _logged(caplog)
        assert "Internal Server Error" in logged  # the capture did see the logs
        for leak in (SECRET, WRONG_SECRET, good, bad, good[7:], BODY_MARKER):
            assert leak not in logged
            assert leak not in repr(events)


def _crash(*args: object, **kwargs: object) -> None:
    raise RuntimeError("database is down")


@pytest.mark.integration
@pytest.mark.django_db
class TestProviderPresetsOverHttp:
    """The headers as the providers spell them reach the use case through
    Django's request headers (K134.4)."""

    @pytest.mark.parametrize(
        ("preset", "name", "headers", "key"),
        [
            (
                "sentry",
                "sentry_issue_created.json",
                {"Sentry-Hook-Resource": "issue", "Request-ID": "req-9"},
                "req-9",
            ),
            (
                "github_issues",
                "github_issues_opened.json",
                {"X-GitHub-Event": "issues", "X-GitHub-Delivery": "gh-9"},
                "gh-9",
            ),
            ("typeform", "typeform_form_response.json", {}, "LtWXD3crgy"),
            ("tally", "tally_form_response.json", {}, "a4cb511e-d513-4fa5-baee-b815d718dfd1"),
        ],
    )
    def test_a_real_delivery_becomes_a_task(
        self,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        preset: str,
        name: str,
        headers: dict[str, str],
        key: str,
    ) -> None:
        integration = preset_integration(preset)
        body = body_of(real_payload(name))

        with django_capture_on_commit_callbacks(execute=False):
            response = _post(integration, body, provider_headers(preset, body, **headers))

        assert (response.status_code, response.json()) == (202, {"status": "accepted"})
        delivery = IntegrationDelivery.objects.get(integration=integration)
        worker.apply_delivery(delivery.pk)
        assert _effects(integration) == (1, ["applied"])
        assert IntegrationDelivery.objects.get(pk=delivery.pk).key == key

    def test_a_github_ping_is_accepted_and_ignored(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        integration = preset_integration("github_issues")
        body = body_of({"zen": "Design for failure.", "hook_id": 1})
        headers = provider_headers(
            "github_issues", body, **{"X-GitHub-Event": "ping", "X-GitHub-Delivery": "p-1"}
        )

        with django_capture_on_commit_callbacks(execute=False):
            response = _post(integration, body, headers)
        worker.apply_delivery(IntegrationDelivery.objects.get(integration=integration).pk)

        assert response.status_code == 202
        assert _effects(integration) == (0, ["ignored"])


# A board's Integrations (K134.5; its own area from K140, in the board's
# settings since K418, test_board_integrations_views.py): thin views over
# the use cases the MCP tools call (and the UI-only secret ones). The public
# form's tabs are in test_form_tabs_view.py (K135.3).


def _member_of(integration: Integration) -> Client:
    client = Client()
    client.force_login(MembershipFactory.create(workspace=integration.board.workspace).user)
    return client


def _detail(integration: Integration, tab: str = "connect") -> str:
    return (
        reverse("integrations:detail", args=[integration.board_id, integration.pk]) + f"?tab={tab}"
    )


def _new_integration(**fields: object) -> Integration:
    """Needs secret: on, no secret yet, as create_integration leaves it."""
    return IntegrationFactory.create(**fields)


def _text(response: Any) -> str:
    return response.content.decode()


@pytest.mark.integration
@pytest.mark.django_db
class TestIntegrationsList:
    def test_lists_each_integration_with_its_column_last_delivery_and_status(self) -> None:
        needs_secret = _new_integration(name="Bug form", preset="typeform")
        on = on_integration(column=needs_secret.column, name="Backups")
        off = on_integration(column=needs_secret.column, name="Old hook", enabled=False)
        IntegrationDeliveryFactory.create(integration=on)
        hidden = _new_integration(name="Someone else's")

        page = _text(
            _member_of(needs_secret).get(
                reverse("integrations:board", args=[needs_secret.board_id])
            )
        )

        assert hidden.name not in page
        assert "Typeform · new tasks go to To do" in page
        rows = re.findall(r'data-integration-row="(\d+)".*?</li>', page, re.S)
        assert [int(pk) for pk in rows] == [on.pk, needs_secret.pk, off.pk]
        assert re.search(
            rf'data-integration-row="{on.pk}".*?0\xa0minutes ago.*?On</span>', page, re.S
        )
        assert re.search(
            rf'data-integration-row="{needs_secret.pk}".*?No deliveries yet.*?Needs secret</span>',
            page,
            re.S,
        )
        assert re.search(rf'data-integration-row="{off.pk}".*?Off</span>', page, re.S)

    def test_needs_a_signed_in_person(self) -> None:
        response = Client().get(reverse("integrations:list"))

        assert response.status_code == 302


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateIntegration:
    def test_creates_one_and_opens_its_connect_tab(self) -> None:
        column = ColumnFactory.create(name="Backlog")
        client = Client()
        client.force_login(MembershipFactory.create(workspace=column.board.workspace).user)

        response = client.post(
            reverse("integrations:board", args=[column.board_id]),
            {"preset": "sentry", "name": "Sentry", "column_id": column.pk},
        )

        created = Integration.objects.get(board=column.board)
        assert (created.name, created.preset, created.column_id) == ("Sentry", "sentry", column.pk)
        assert created.title_template == "{data.issue.shortId}: {data.issue.title}"
        assert response.status_code == 302
        assert response["Location"] == _detail(created)

    def test_an_error_comes_back_with_the_dialog_open_and_what_was_typed(self) -> None:
        taken = _new_integration(name="Sentry")

        response = _member_of(taken).post(
            reverse("integrations:board", args=[taken.board_id]),
            {"preset": "sentry", "name": "sentry", "column_id": taken.column_id},
        )

        page = _text(response)
        assert response.status_code == 422
        assert re.search(r'<dialog id="new-integration-dialog"[^>]*\sopen', page)
        assert "already" in page
        assert re.search(r'id="new-integration-name" name="name" value="sentry"', page)
        assert Integration.objects.filter(board=taken.board).count() == 1

    def test_a_column_of_another_workspace_is_refused(self) -> None:
        mine = _new_integration()
        theirs = ColumnFactory.create()

        response = _member_of(mine).post(
            reverse("integrations:board", args=[mine.board_id]),
            {"preset": "generic_json", "name": "Hook", "column_id": theirs.pk},
        )

        assert response.status_code == 422
        assert not Integration.objects.filter(board=theirs.board).exists()

    def test_needs_the_csrf_token(self) -> None:
        integration = _new_integration()
        client = Client(enforce_csrf_checks=True)
        client.force_login(MembershipFactory.create(workspace=integration.board.workspace).user)

        response = client.post(
            reverse("integrations:board", args=[integration.board_id]),
            {"preset": "generic_json", "name": "Hook", "column_id": integration.column_id},
        )

        assert response.status_code == 403


@pytest.mark.integration
@pytest.mark.django_db
class TestConnectTab:
    def test_shows_the_delivery_url_and_how_to_set_the_secret(self) -> None:
        integration = _new_integration(preset="github_issues")

        page = _text(_member_of(integration).get(_detail(integration)))

        url = "http://testserver" + reverse("integrations:hook", args=[integration.public_id])
        assert f'value="{url}"' in page
        assert "Generate secret" in page
        assert "X-Hub-Signature-256" in page

    def test_sentry_pastes_its_own_client_secret(self) -> None:
        integration = _new_integration(preset="sentry")
        client = _member_of(integration)

        page = _text(client.get(_detail(integration)))
        response = client.post(
            reverse("integrations:paste_secret", args=[integration.pk]),
            {"secret": "sentry-client-secret-0123456789"},  # pragma: allowlist secret
        )

        assert "Client Secret" in page
        assert "Generate secret" not in page
        integration.refresh_from_db()
        assert integration.secret == "sentry-client-secret-0123456789"  # pragma: allowlist secret
        assert response.status_code == 302
        after = _text(client.get(response["Location"]))
        assert "sentry-client-secret-0123456789" not in after  # pragma: allowlist secret
        assert "Replace secret" in after

    def test_a_generated_secret_is_shown_once_and_never_cached(self) -> None:
        integration = _new_integration()
        client = _member_of(integration)

        response = client.post(
            reverse("integrations:generate_secret", args=[integration.pk]),
            {"verification": "hmac"},
        )

        [secret] = re.findall(r"symh_[\w-]+", _text(response))
        integration.refresh_from_db()
        assert integration.secret == secret
        assert "no-store" in response["Cache-Control"]
        assert "Copy this secret now" in _text(response)
        later = _text(client.get(_detail(integration)))
        assert secret not in later
        assert "Rotate secret" in later

    def test_generic_json_may_use_a_bearer_token(self) -> None:
        integration = _new_integration()

        response = _member_of(integration).post(
            reverse("integrations:generate_secret", args=[integration.pk]),
            {"verification": "token"},
        )

        [token] = re.findall(r"symh_[\w-]+", _text(response))
        integration.refresh_from_db()
        assert (integration.verification, integration.secret) == ("token", "")
        assert token not in integration.token_hash

    def test_rotate_asks_for_confirmation_first(self) -> None:
        integration = on_integration()
        client = _member_of(integration)

        page = _text(client.get(_detail(integration)))
        confirming = _text(client.get(_detail(integration) + "&confirm=rotate"))

        dialog = r'<dialog id="rotate-secret-dialog"[^>]*role="alertdialog"'
        assert re.search(dialog + r"(?![^>]*\sopen)[^>]*>", page)
        assert re.search(dialog + r"[^>]*\sopen", confirming)
        assert re.search(
            r'id="rotate-secret-dialog".*?action="'
            + re.escape(reverse("integrations:generate_secret", args=[integration.pk])),
            page,
            re.S,
        )

    def test_turns_off_and_on(self) -> None:
        integration = on_integration()
        client = _member_of(integration)
        url = reverse("integrations:set_enabled", args=[integration.pk])

        client.post(url, {"enabled": "0"})
        integration.refresh_from_db()
        off = integration.enabled
        client.post(url, {"enabled": "1"})
        integration.refresh_from_db()

        assert (off, integration.enabled) == (False, True)

    def test_another_workspaces_integration_is_404(self) -> None:
        integration = _new_integration()
        stranger = _member_of(_new_integration())

        assert stranger.get(_detail(integration)).status_code == 404
        response = stranger.post(
            reverse("integrations:generate_secret", args=[integration.pk]),
            {"verification": "hmac"},
        )
        assert response.status_code == 404
        integration.refresh_from_db()
        assert integration.secret == ""


@pytest.mark.integration
@pytest.mark.django_db
class TestMappingTab:
    @pytest.mark.parametrize(
        ("preset", "title"),
        [
            ("generic_json", "Nightly backup failed"),
            ("sentry", "SYMBAN-4F: KeyError column_id in move_task"),
            ("github_issues", "symban#412: Board switcher loses focus on Esc"),
            ("typeform", "Bug report: new response"),
            ("tally", "Bug report: new response"),
        ],
    )
    def test_each_presets_example_previews_its_task(self, preset: str, title: str) -> None:
        column = ColumnFactory.create()
        create_integration.execute(
            column.board.workspace_id, column.pk, preset, preset, actor=a_person()
        )
        integration = Integration.objects.get(board=column.board)

        page = _text(_member_of(integration).get(_detail(integration, "mapping")))

        assert f'<p class="integration-preview-title">{title}</p>' in page
        assert "Not in the example" not in page

    def test_the_live_preview_renders_the_templates_being_typed(self) -> None:
        integration = _new_integration()

        response = _member_of(integration).post(
            reverse("integrations:preview", args=[integration.pk]),
            {
                "title_template": "[{severity}] {title}",
                "description_template": "{nowhere}",
                "group_by_template": "",
                "sample": '{"title": "Disk full", "severity": "high"}',
            },
            headers={"HX-Request": "true"},
        )

        page = _text(response)
        assert response.status_code == 200
        assert "<html" not in page
        assert '<p class="integration-preview-title">[high] Disk full</p>' in page
        assert "Not in the example" in page
        assert "{nowhere}" in page
        integration.refresh_from_db()
        assert integration.title_template == "{title}"

    def test_an_example_that_is_not_json_says_so(self) -> None:
        integration = _new_integration()

        response = _member_of(integration).post(
            reverse("integrations:preview", args=[integration.pk]),
            {"title_template": "{title}", "sample": "{oops"},
            headers={"HX-Request": "true"},
        )

        assert response.status_code == 200
        assert 'role="alert"' in _text(response)

    def test_saves_the_mapping_and_the_assignee(self) -> None:
        integration = _new_integration()
        agent = AgentFactory.create(board=integration.board, workspace=integration.board.workspace)

        response = _member_of(integration).post(
            reverse("integrations:mapping", args=[integration.pk]),
            {
                "title_template": "{title}!",
                "description_template": "",
                "group_by_template": "{host}",
                "assignee_agent_id": agent.pk,
                "sample": "{}",
            },
        )

        assert response.status_code == 302
        integration.refresh_from_db()
        assert (
            integration.title_template,
            integration.group_by_template,
            integration.assignee_agent_id,
        ) == ("{title}!", "{host}", agent.pk)

    def test_an_invalid_template_comes_back_with_the_error_and_what_was_typed(self) -> None:
        integration = _new_integration()

        response = _member_of(integration).post(
            reverse("integrations:mapping", args=[integration.pk]),
            {"title_template": "", "description_template": "{x}", "group_by_template": ""},
        )

        assert response.status_code == 422
        assert 'role="alert"' in _text(response)
        assert ">{x}</textarea>" in _text(response)
        integration.refresh_from_db()
        assert integration.description_template == "{description}"


@pytest.mark.integration
@pytest.mark.django_db
class TestRulesTab:
    def test_saves_the_action_rules_closing_column_and_grouped_done(self) -> None:
        integration = preset_integration("sentry")
        review = ColumnFactory.create(board=integration.board, name="Review")
        client = _member_of(integration)

        page = _text(client.get(_detail(integration, "rules")))
        response = client.post(
            reverse("integrations:rules", args=[integration.pk]),
            {
                **{f"rule:{event}": action for event, action in integration.action_rules.items()},
                "rule:resolved": "ignore",
                "column_id": integration.column_id,
                "close_column_id": review.pk,
                "on_grouped_done": "new",
            },
        )

        assert 'name="rule:resolved"' in page
        assert response.status_code == 302
        integration.refresh_from_db()
        assert integration.action_rules["resolved"] == "ignore"
        assert (integration.close_column_id, integration.on_grouped_done) == (review.pk, "new")

    def test_closing_into_the_destination_is_refused(self) -> None:
        integration = preset_integration("sentry")

        response = _member_of(integration).post(
            reverse("integrations:rules", args=[integration.pk]),
            {
                **{f"rule:{event}": action for event, action in integration.action_rules.items()},
                "column_id": integration.column_id,
                "close_column_id": integration.column_id,
                "on_grouped_done": "reopen",
            },
        )

        assert response.status_code == 422
        assert "The closing column must not be the column new tasks go to" in _text(response)
        integration.refresh_from_db()
        assert integration.close_column_id is None

    def test_a_preset_without_actions_only_sets_what_a_done_group_does(self) -> None:
        integration = _new_integration()

        response = _member_of(integration).post(
            reverse("integrations:rules", args=[integration.pk]),
            {"column_id": integration.column_id, "on_grouped_done": "new"},
        )

        assert response.status_code == 302
        integration.refresh_from_db()
        assert (integration.on_grouped_done, integration.action_rules) == ("new", {})


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveRulesTab:
    def test_generic_json_sets_its_event_field_and_adds_a_move_rule(self) -> None:
        integration = _new_integration(group_by_template="{user_id}")
        later = ColumnFactory.create(board=integration.board, name="Agent connected")
        client = _member_of(integration)

        page = _text(client.get(_detail(integration, "rules")))
        response = client.post(
            reverse("integrations:rules", args=[integration.pk]),
            {
                "column_id": integration.column_id,
                "on_grouped_done": "reopen",
                "action_path": "event",
                "new_rule_value": "agent_connected",
                "new_rule_action": f"move:{later.pk}",
            },
        )

        assert 'name="action_path"' in page
        assert response.status_code == 302
        integration.refresh_from_db()
        assert (integration.action_path, integration.action_rules) == (
            "event",
            {"agent_connected": {"move_to": later.pk}},
        )

    def test_a_move_rule_shows_its_column_chosen(self) -> None:
        later = ColumnFactory.create(name="First card")
        integration = _new_integration(
            column__board=later.board,
            group_by_template="{user_id}",
            action_path="event",
            action_rules={"first_card": {"move_to": later.pk}},
        )

        page = _text(_member_of(integration).get(_detail(integration, "rules")))

        assert '<optgroup label="Move to column">' in page
        assert f'<option value="move:{later.pk}" selected>First card</option>' in page

    def test_editing_a_rule_into_a_move_keeps_the_others(self) -> None:
        integration = _new_integration(
            group_by_template="{user_id}",
            action_path="event",
            action_rules={"signup": "create", "first_card": "ignore"},
        )
        later = ColumnFactory.create(board=integration.board)

        response = _member_of(integration).post(
            reverse("integrations:rules", args=[integration.pk]),
            {
                "column_id": integration.column_id,
                "on_grouped_done": "reopen",
                "action_path": "event",
                "rule:signup": "create",
                "rule:first_card": f"move:{later.pk}",
            },
        )

        assert response.status_code == 302
        integration.refresh_from_db()
        assert integration.action_rules == {"signup": "create", "first_card": {"move_to": later.pk}}

    def test_a_move_without_group_by_comes_back_with_the_error(self) -> None:
        integration = _new_integration()

        response = _member_of(integration).post(
            reverse("integrations:rules", args=[integration.pk]),
            {
                "column_id": integration.column_id,
                "on_grouped_done": "reopen",
                "action_path": "event",
                "new_rule_value": "first_card",
                "new_rule_action": f"move:{integration.column_id}",
            },
        )

        assert response.status_code == 422
        assert "Move to column needs Group by" in _text(response)
        integration.refresh_from_db()
        assert (integration.action_path, integration.action_rules) == ("", {})

    def test_a_provider_preset_has_no_event_field(self) -> None:
        integration = preset_integration("sentry")

        page = _text(_member_of(integration).get(_detail(integration, "rules")))

        assert 'name="action_path"' not in page
        assert '<optgroup label="Move to column">' in page


@pytest.mark.integration
@pytest.mark.django_db
class TestDeliveriesTab:
    def test_a_move_says_where_the_task_went(self) -> None:
        integration = on_integration()
        task = TaskFactory.create(column=integration.column, title="Ana")
        IntegrationDeliveryFactory.create(
            integration=integration, status="applied", effect="moved", task=task
        )

        page = _text(_member_of(integration).get(_detail(integration, "deliveries")))

        assert f">{task.key}</a> forward" in page

    def test_lists_what_each_delivery_did_never_its_content(self) -> None:
        integration = on_integration()
        task = TaskFactory.create(column=integration.column, title="Disk full")
        IntegrationDeliveryFactory.create(
            integration=integration,
            status="applied",
            effect="created",
            task=task,
            extracted={"title": "Secret payload title", "description": "", "group": ""},
        )
        IntegrationDeliveryFactory(
            integration=integration, status="rejected", key="", reason="Signature does not match."
        )

        page = _text(_member_of(integration).get(_detail(integration, "deliveries")))

        assert "Secret payload title" not in page
        assert "Signature does not match." in page
        board_task = reverse("boards:task", args=[integration.board_id, task.pk])
        assert re.search(rf'Created <a href="{board_task}"[^>]*>{task.key}</a>', page)


@pytest.mark.integration
@pytest.mark.django_db
class TestPageEdges:
    def test_a_new_integration_without_a_column_is_refused(self) -> None:
        integration = _new_integration()

        response = _member_of(integration).post(
            reverse("integrations:board", args=[integration.board_id]),
            {"preset": "sentry", "name": "Sentry"},
        )

        assert response.status_code == 422
        assert "the column new tasks go to" in _text(response)

    def test_an_unknown_tab_shows_connect(self) -> None:
        integration = _new_integration()

        page = _text(_member_of(integration).get(_detail(integration, "nope")))

        assert re.search(r'\?tab=connect" aria-current="page"', page)

    def test_a_bad_pasted_secret_reopens_the_replace_dialog_without_it(self) -> None:
        integration = on_integration(preset="sentry")

        response = _member_of(integration).post(
            reverse("integrations:paste_secret", args=[integration.pk]), {"secret": "  "}
        )

        page = _text(response)
        assert response.status_code == 422
        assert re.search(r'<dialog id="rotate-secret-dialog"[^>]*\sopen', page)
        assert 'role="alert"' in page
        integration.refresh_from_db()
        assert integration.secret == SECRET

    def test_the_secret_and_switch_of_another_workspace_are_404(self) -> None:
        integration = on_integration()
        stranger = _member_of(_new_integration())

        pasted = stranger.post(
            reverse("integrations:paste_secret", args=[integration.pk]), {"secret": "x" * 20}
        )
        switched = stranger.post(
            reverse("integrations:set_enabled", args=[integration.pk]), {"enabled": "0"}
        )

        assert (pasted.status_code, switched.status_code) == (404, 404)
        integration.refresh_from_db()
        assert (integration.secret, integration.enabled) == (SECRET, True)

    def test_a_bad_switch_value_changes_nothing(self) -> None:
        integration = on_integration()

        response = _member_of(integration).post(
            reverse("integrations:set_enabled", args=[integration.pk]), {"enabled": "maybe"}
        )

        assert response.status_code == 302
        integration.refresh_from_db()
        assert integration.enabled is True

    def test_the_preview_button_without_js_shows_the_tab_with_what_was_typed(self) -> None:
        integration = _new_integration()

        response = _member_of(integration).post(
            reverse("integrations:preview", args=[integration.pk]),
            {"title_template": "Hi {who}", "sample": '{"who": "Ana"}'},
        )

        page = _text(response)
        assert "<html" in page
        assert 'value="Hi {who}"' in page
        assert '<p class="integration-preview-title">Hi Ana</p>' in page

    def test_an_unknown_action_is_refused(self) -> None:
        integration = preset_integration("sentry")

        response = _member_of(integration).post(
            reverse("integrations:rules", args=[integration.pk]),
            {"rule:created": "explode", "on_grouped_done": "reopen"},
        )

        assert response.status_code == 422
        integration.refresh_from_db()
        assert integration.action_rules["created"] == "create"


# ---------------------------------------------------------------------------
# Email to a board (K136.1): Resend's inbound webhook and the Address tab.

EMAIL_HOOK = "/hooks/email/resend/"
ALLOWED_ANA = email_json(EmailSettings(allowed_senders=("ana@example.com",)))


def _post_email(body: bytes, headers: dict[str, str] | None = None) -> Any:
    # Resend has no session and no CSRF cookie: the check stays on.
    client = Client(enforce_csrf_checks=True)
    return client.post(
        EMAIL_HOOK,
        body,
        content_type="application/json",
        headers=svix_headers(body) if headers is None else headers,
    )


# Any: pytest-django's `settings` fixture (a SettingsWrapper it does not export).
def _receiving_on(settings: Any) -> None:
    for name, value in INBOUND_SETTINGS.items():
        setattr(settings, name, value)


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailHook:
    @pytest.fixture(autouse=True)
    def _on(self, settings: Any) -> None:
        _receiving_on(settings)

    def test_the_route_is_the_one_resend_is_given(self) -> None:
        assert reverse("integrations:email_hook") == EMAIL_HOOK

    def test_a_signed_email_is_recorded_and_answered_200(self) -> None:
        inbox = EmailIntegrationFactory.create(address_token=ADDRESS_TOKEN, email=ALLOWED_ANA)

        response = _post_email(email_event())

        assert response.status_code == 200
        assert response.json() == {"accepted": 1, "duplicates": 0, "rejected": 0, "unmatched": 0}
        assert list(
            IntegrationDelivery.objects.filter(integration=inbox).values_list("status", "key")
        ) == [("received", "111-222-333@email.example.com")]

    def test_replay_the_same_webhook_is_a_duplicate_with_no_new_row(self) -> None:
        inbox = EmailIntegrationFactory.create(address_token=ADDRESS_TOKEN, email=ALLOWED_ANA)
        body = email_event()
        headers = svix_headers(body)

        first, again = _post_email(body, headers), _post_email(body, headers)

        assert (first.status_code, again.status_code) == (200, 200)
        assert again.json()["duplicates"] == 1
        assert list(
            IntegrationDelivery.objects.filter(integration=inbox).values_list("status", "replays")
        ) == [("received", 1)]

    def test_a_sender_not_allowed_is_still_200_so_resend_does_not_retry(self) -> None:
        inbox = EmailIntegrationFactory.create(address_token=ADDRESS_TOKEN, email=ALLOWED_ANA)

        response = _post_email(email_event(**{"from": "mallory@evil.test"}))

        assert (response.status_code, response.json()["rejected"]) == (200, 1)
        assert IntegrationDelivery.objects.get(integration=inbox).status == "rejected"

    def test_a_bad_signature_is_401_and_records_nothing(self) -> None:
        EmailIntegrationFactory.create(address_token=ADDRESS_TOKEN, email=ALLOWED_ANA)

        response = _post_email(email_event(), svix_headers(b"another body"))

        assert response.status_code == 401
        assert response.json() == {"error": "Signature does not match."}
        assert IntegrationDelivery.objects.count() == 0

    @pytest.mark.parametrize("timestamp", ["1" * 400, "1" * 5000])
    def test_a_huge_timestamp_is_401_not_a_crash(self, timestamp: str) -> None:
        body = email_event()
        headers = {**svix_headers(body), "svix-timestamp": timestamp}

        response = _post_email(body, headers)

        assert response.status_code == 401
        assert IntegrationDelivery.objects.count() == 0

    def test_a_malformed_event_is_400(self) -> None:
        response = _post_email(email_event(to="nobody"))

        assert response.status_code == 400
        assert response.json() == {"error": "The email event is malformed."}

    def test_off_without_the_variables_is_404(self, settings: Any) -> None:
        settings.RESEND_INBOUND_WEBHOOK_SECRET = ""

        response = _post_email(email_event())

        assert (response.status_code, response.json()) == (
            404,
            {"error": "Receiving email is off."},
        )

    def test_a_body_over_256_kb_is_413(self) -> None:
        body = b"x" * (MAX_BODY_BYTES + 1)

        assert _post_email(body).status_code == 413

    def test_only_post(self) -> None:
        assert Client().get(EMAIL_HOOK).status_code == 405


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestNothingOfAnEmailLeaks:
    @pytest.fixture(autouse=True)
    def _setup(self, settings: Any) -> None:
        settings.ALLOWED_HOSTS = ["testserver"]
        _receiving_on(settings)

    def test_no_address_token_signature_secret_or_subject_in_logs_or_sentry(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        EmailIntegrationFactory.create(address_token=ADDRESS_TOKEN, email=ALLOWED_ANA)
        subject = "subject-content-9c1e"
        body = email_event(subject=subject, to=[address(), address("zzzzzzzzzz")])
        headers = svix_headers(body)
        monkeypatch.setattr(django, "setup", lambda *args, **kwargs: None)
        caplog.set_level(logging.DEBUG)
        caplog.set_level(logging.DEBUG, logger="django.request")
        monkeypatch.setattr(logging.getLogger("django.request"), "handlers", [caplog.handler])

        with recording_sentry() as sentry_events:
            accepted = asgi_request(
                "POST",
                EMAIL_HOOK,
                body=body,
                content_type="application/json",
                **{name.replace("-", "_"): value for name, value in headers.items()},
            )
            monkeypatch.setattr(delivery_gateway, "insert_received", _crash)
            other = email_event(subject=subject, message_id="<other@example.com>")
            other_headers = svix_headers(other)
            crashed = asgi_request(
                "POST",
                EMAIL_HOOK,
                body=other,
                content_type="application/json",
                **{name.replace("-", "_"): value for name, value in other_headers.items()},
            )
            events = sentry_events()

        assert (accepted, crashed) == (200, 500)
        [event] = events
        assert event["request"]["headers"] == {
            "host": "testserver",
            "content-type": "application/json",
        }
        logged = _logged(caplog)
        assert "matched no integration" in logged  # the capture did see the logs
        leaks = (
            ADDRESS_TOKEN,
            "zzzzzzzzzz",
            INBOUND_SETTINGS["RESEND_INBOUND_WEBHOOK_SECRET"],
            headers["svix-signature"][3:],
            other_headers["svix-signature"][3:],
            subject,
            "ana@example.com",
        )
        for leak in leaks:
            assert leak not in logged
            assert leak not in repr(events)


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailOnThePage:
    def test_the_list_shows_an_email_integration_needing_its_address(self) -> None:
        inbox = EmailIntegrationFactory.create(name="Alerts")

        page = _text(_member_of(inbox).get(reverse("integrations:board", args=[inbox.board_id])))

        assert re.search(
            rf'data-integration-row="{inbox.pk}".*?Email.*?Needs address</span>', page, re.S
        )

    @pytest.mark.parametrize("tab", ["", "connect", "mapping"])
    def test_its_page_opens_on_the_address_tab(self, tab: str) -> None:
        inbox = EmailIntegrationFactory.create()

        response = _member_of(inbox).get(_detail(inbox, tab))

        page = _text(response)
        assert response.status_code == 200
        assert re.search(r'\?tab=address" aria-current="page"', page)
        assert "?tab=deliveries" in page
        assert "?tab=connect" not in page
        assert "?tab=mapping" not in page
        assert "Create address" in page
        assert "Turn off" not in page  # nothing to turn off before it has an address

    def test_create_address_shows_it_on_the_address_tab(self) -> None:
        inbox = EmailIntegrationFactory.create(name="Grafana alerts")
        client = _member_of(inbox)

        response = client.post(reverse("integrations:email_address", args=[inbox.pk]), follow=True)

        inbox.refresh_from_db()
        page = _text(response)
        assert is_address_token(inbox.address_token)
        assert f"grafana-alerts-{inbox.address_token}@in.symban.app" in page
        assert "Change address" in page
        assert re.search(r"integration-status-on", page)

    def test_change_address_asks_first_then_replaces_it(self) -> None:
        inbox = EmailIntegrationFactory.create(address_token=ADDRESS_TOKEN)
        client = _member_of(inbox)

        asked = _text(client.get(_detail(inbox, "address") + "&confirm=change"))
        client.post(reverse("integrations:email_address", args=[inbox.pk]))

        inbox.refresh_from_db()
        assert "stops working at once" in asked
        assert inbox.address_token not in ("", ADDRESS_TOKEN)

    def test_another_workspaces_integration_is_404(self) -> None:
        inbox = EmailIntegrationFactory.create()
        stranger = _member_of(EmailIntegrationFactory.create())

        response = stranger.post(reverse("integrations:email_address", args=[inbox.pk]))

        inbox.refresh_from_db()
        assert response.status_code == 404
        assert inbox.address_token == ""

    def test_another_preset_has_no_address_to_create(self) -> None:
        integration = IntegrationFactory.create()

        response = _member_of(integration).post(
            reverse("integrations:email_address", args=[integration.pk])
        )

        assert response.status_code == 404

    def test_preset_email_without_its_kind_is_not_a_tool(self) -> None:
        column = ColumnFactory.create()
        client = Client()
        client.force_login(MembershipFactory.create(workspace=column.board.workspace).user)

        response = client.post(
            reverse("integrations:board", args=[column.board_id]),
            {"preset": "email", "name": "Inbox", "column_id": column.pk},
        )

        # An email address is picked as a kind ("An email address", K136.3),
        # never as one of the tools.
        assert response.status_code == 422
        assert not Integration.objects.filter(board=column.board).exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestSignupsOnThePage:
    def test_the_list_shows_it_on_with_no_secret(self) -> None:
        signups = SignupsIntegrationFactory.create(name="New accounts")

        page = _text(
            _member_of(signups).get(reverse("integrations:board", args=[signups.board_id]))
        )

        assert re.search(
            rf'data-integration-row="{signups.pk}".*?Sign-ups to this Symban.*?On</span>',
            page,
            re.S,
        )

    @pytest.mark.parametrize("tab", ["", "connect", "mapping"])
    def test_its_page_has_no_url_to_connect(self, tab: str) -> None:
        signups = SignupsIntegrationFactory.create()

        response = _member_of(signups).get(_detail(signups, tab))

        page = _text(response)
        assert response.status_code == 200
        assert re.search(r'\?tab=mapping" aria-current="page"', page)
        assert "?tab=rules" in page
        assert "?tab=deliveries" in page
        assert "?tab=connect" not in page
        assert signups.public_id not in page

    def test_it_is_not_a_tool_of_the_new_dialog(self) -> None:
        column = ColumnFactory.create()
        client = Client()
        client.force_login(MembershipFactory.create(workspace=column.board.workspace).user)

        response = client.post(
            reverse("integrations:board", args=[column.board_id]),
            {"preset": "signups", "name": "Sign-ups", "column_id": column.pk},
        )

        # The operator's one sign-ups integration is created over MCP.
        assert response.status_code == 422
        assert not Integration.objects.filter(board=column.board).exists()
