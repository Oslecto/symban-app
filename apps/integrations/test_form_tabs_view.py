"""The public form in the Integrations area (K135.3, K140 prototype screen
2 and 3): "New integration" asks what sends the requests, and a form has
its Form, Share and Deliveries tabs. Thin views over the use cases the
MCP tools call (create_integration, update_integration,
preview_integration, set_integration_enabled, list_integration_deliveries).
"""

import re
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.boards.factories import ColumnFactory
from apps.integrations.domain.exceptions import RateLimitUnavailable
from apps.integrations.domain.form_sending import BlockedReason
from apps.integrations.domain.public_form import DEFAULT_FORM, form_json
from apps.integrations.factories import FormIntegrationFactory, IntegrationFactory
from apps.integrations.gateways import ratelimit_gateway
from apps.integrations.models import Integration
from apps.workspaces.factories import MembershipFactory


def _member_of(integration: Integration) -> Client:
    client = Client()
    client.force_login(MembershipFactory.create(workspace=integration.board.workspace).user)
    return client


def _detail(integration: Integration, tab: str | None = None) -> str:
    url = reverse("integrations:detail", args=[integration.board_id, integration.pk])
    return url if tab is None else f"{url}?tab={tab}"


def _text(response: Any) -> str:
    return response.content.decode()


def _form_post(integration: Integration, **changes: object) -> dict[str, object]:
    """What the Form tab posts for the default form, with `changes`."""
    data: dict[str, object] = {
        "column_id": integration.column_id,
        "title": "Send us a request",
        "intro": "Tell us what you need.",
        "success": "Thanks!",
        "subject_label": "Subject",
        "details_label": "Details",
        "details_required": "on",
        "email_label": "Your email",
        "email_required": "on",
        "extra-0-label": "What is it about?",
        "extra-0-kind": "choice",
        "extra-0-options": "A question\nSomething else",
    }
    data.update(changes)
    return {key: value for key, value in data.items() if value is not None}


def _stored_form(integration: Integration) -> dict[str, Any]:
    integration.refresh_from_db()
    return integration.form


@pytest.mark.integration
@pytest.mark.django_db
class TestNewIntegrationDialog:
    def test_asks_what_sends_the_requests(self) -> None:
        column = ColumnFactory.create()
        client = Client()
        client.force_login(MembershipFactory.create(workspace=column.board.workspace).user)

        page = _text(
            client.get(reverse("integrations:board", args=[column.board_id]), {"new": "1"})
        )

        assert "What sends the requests?" in page
        assert re.search(r'name="kind" value="tool"[^>]*checked', page)
        assert re.search(r'name="kind" value="form"', page)
        assert re.search(r'name="kind" value="email"', page)
        assert re.search(r'name="preset" value="sentry"', page)
        assert 'name="preset" value="form"' not in page

    def test_creates_a_public_form_and_opens_its_form_tab(self) -> None:
        column = ColumnFactory.create(name="Backlog")
        client = Client()
        client.force_login(MembershipFactory.create(workspace=column.board.workspace).user)

        response = client.post(
            reverse("integrations:board", args=[column.board_id]),
            # The tool list still posts its checked preset: the kind wins.
            {"kind": "form", "preset": "sentry", "name": "Requests", "column_id": column.pk},
        )

        created = Integration.objects.get(board=column.board)
        assert (created.preset, created.name, created.column_id) == ("form", "Requests", column.pk)
        assert created.form == form_json(DEFAULT_FORM)
        assert response.status_code == 302
        assert response["Location"] == _detail(created, "form")

    def test_an_error_keeps_the_kind_that_was_picked(self) -> None:
        taken = FormIntegrationFactory.create(name="Requests")

        response = _member_of(taken).post(
            reverse("integrations:board", args=[taken.board_id]),
            {"kind": "form", "name": "requests", "column_id": taken.column_id},
        )

        assert response.status_code == 422
        assert re.search(r'name="kind" value="form"[^>]*checked', _text(response))

    def test_new_tasks_go_to_the_board_s_first_column_by_default(self) -> None:
        backlog = ColumnFactory.create(name="Backlog", position=0)
        ColumnFactory.create(board=backlog.board, name="To do", position=1)
        client = Client()
        client.force_login(MembershipFactory.create(workspace=backlog.board.workspace).user)

        page = _text(
            client.get(reverse("integrations:board", args=[backlog.board_id]), {"new": "1"})
        )

        selected = re.findall(r'<option value="(\d+)" selected>', page)
        assert selected == [str(backlog.pk)]


@pytest.mark.integration
@pytest.mark.django_db
class TestListRows:
    def test_each_row_says_its_kind(self) -> None:
        form = FormIntegrationFactory.create(name="Requests", column__name="Backlog")
        hook = IntegrationFactory.create(column=form.column, name="Forms", preset="typeform")

        page = _text(_member_of(form).get(reverse("integrations:board", args=[form.board_id])))

        assert f"Bring requests into {form.board.name} from another tool, a public form" in page
        assert re.search(
            rf'data-integration-row="{form.pk}".*?Form · anyone with the link · '
            r"new tasks go to Backlog",
            page,
            re.S,
        )
        assert re.search(
            rf'data-integration-row="{hook.pk}".*?Webhook · Typeform · new tasks go to Backlog',
            page,
            re.S,
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestFormTab:
    def test_a_form_has_form_share_and_deliveries_tabs(self) -> None:
        form = FormIntegrationFactory.create()

        page = _text(_member_of(form).get(_detail(form)))

        tabs = re.findall(r'\?tab=(\w+)"(?: aria-current="page")?>(\w+)</a>', page)
        assert tabs == [("form", "Form"), ("share", "Share"), ("deliveries", "Deliveries")]
        assert re.search(r'\?tab=form" aria-current="page"', page)

    def test_shows_the_fields_and_the_task_a_request_makes(self) -> None:
        form = FormIntegrationFactory.create(name="Requests", column__name="Backlog")

        page = _text(_member_of(form).get(_detail(form, "form")))

        assert re.search(r'name="title" value="Send us a request"', page)
        assert re.search(r'name="subject_label" value="Subject"', page)
        assert "Always required" in page
        assert re.search(r'name="extra-0-label" value="What is it about\?"', page)
        assert "No agent is assigned, so nothing starts on its own." in page
        # The live preview: the page and the task it makes, as the card shows it.
        assert "Access to the finance dashboard" in page
        assert "What is it about?: A question" in page
        assert "From: ana@example.com" in page
        assert "Created by Requests" in page

    def test_saves_texts_fields_column_and_repeats(self) -> None:
        form = FormIntegrationFactory.create()
        todo = ColumnFactory.create(board=form.board, name="To do")

        response = _member_of(form).post(
            reverse("integrations:form", args=[form.pk]),
            _form_post(
                form,
                column_id=todo.pk,
                title="Ask the ops team",
                details_required=None,
                group_repeats="on",
                **{"extra-0-required": "on"},
            ),
        )

        assert response.status_code == 302
        assert response["Location"] == _detail(form, "form")
        stored = _stored_form(form)
        assert stored["title"] == "Ask the ops team"
        assert stored["intro"] == "Tell us what you need."
        assert stored["success"] == "Thanks!"
        assert stored["details"] == {"label": "Details", "required": False}
        assert stored["fields"] == [
            {
                "label": "What is it about?",
                "kind": "choice",
                "required": True,
                "options": ["A question", "Something else"],
            }
        ]
        assert stored["group_repeats"] is True
        assert form.column_id == todo.pk

    def test_add_field_saves_what_was_typed_with_a_new_field(self) -> None:
        form = FormIntegrationFactory.create()

        _member_of(form).post(
            reverse("integrations:form", args=[form.pk]),
            _form_post(form, title="Typed before adding", add_field="1", add_kind="choice"),
        )

        stored = _stored_form(form)
        assert stored["title"] == "Typed before adding"
        assert stored["fields"][1] == {
            "label": "New choice",
            "kind": "choice",
            "required": False,
            "options": ["Option 1"],
        }

    def test_a_second_new_field_gets_its_own_label(self) -> None:
        form = FormIntegrationFactory.create()

        _member_of(form).post(
            reverse("integrations:form", args=[form.pk]),
            _form_post(
                form,
                add_field="1",
                add_kind="short_text",
                **{"extra-1-label": "New short text", "extra-1-kind": "short_text"},
            ),
        )

        labels = [field["label"] for field in _stored_form(form)["fields"]]
        assert labels == ["What is it about?", "New short text", "New short text 2"]

    def test_remove_drops_that_field(self) -> None:
        form = FormIntegrationFactory.create()

        _member_of(form).post(
            reverse("integrations:form", args=[form.pk]),
            _form_post(
                form,
                remove="0",
                **{"extra-1-label": "Team", "extra-1-kind": "short_text"},
            ),
        )

        assert _stored_form(form)["fields"] == [
            {"label": "Team", "kind": "short_text", "required": False}
        ]

    def test_an_invalid_form_comes_back_with_the_error_and_what_was_typed(self) -> None:
        form = FormIntegrationFactory.create()

        response = _member_of(form).post(
            reverse("integrations:form", args=[form.pk]),
            _form_post(form, title=" ", intro="Kept intro"),
        )

        page = _text(response)
        assert response.status_code == 422
        assert "The form title is required." in page
        assert "Kept intro" in page
        assert _stored_form(form) == form_json(DEFAULT_FORM)

    def test_the_live_preview_shows_the_form_being_typed_unsaved(self) -> None:
        form = FormIntegrationFactory.create()

        response = _member_of(form).post(
            reverse("integrations:form_preview", args=[form.pk]),
            _form_post(form, title="Typed title", **{"extra-0-label": "Area"}),
            HTTP_HX_REQUEST="true",
        )

        page = _text(response)
        assert response.status_code == 200
        assert "<html" not in page
        assert "Typed title" in page
        assert "Area: A question" in page
        assert _stored_form(form) == form_json(DEFAULT_FORM)

    def test_the_preview_says_what_is_wrong(self) -> None:
        form = FormIntegrationFactory.create()

        response = _member_of(form).post(
            reverse("integrations:form_preview", args=[form.pk]),
            _form_post(form, **{"extra-0-label": "Subject"}),
            HTTP_HX_REQUEST="true",
        )

        assert "Each field needs its own label" in _text(response)

    def test_the_preview_button_without_js_shows_the_tab_with_what_was_typed(self) -> None:
        form = FormIntegrationFactory.create()

        response = _member_of(form).post(
            reverse("integrations:form_preview", args=[form.pk]),
            _form_post(form, title="Typed title"),
        )

        page = _text(response)
        assert response.status_code == 200
        assert re.search(r'name="title" value="Typed title"', page)
        assert _stored_form(form) == form_json(DEFAULT_FORM)

    def test_a_webhook_has_no_form_tab(self) -> None:
        hook = IntegrationFactory.create()
        client = _member_of(hook)

        response = client.post(reverse("integrations:form", args=[hook.pk]), _form_post(hook))

        assert response.status_code == 404
        assert "?tab=form" not in _text(client.get(_detail(hook)))

    def test_another_workspaces_form_is_404(self) -> None:
        form = FormIntegrationFactory.create()
        stranger = _member_of(FormIntegrationFactory.create())

        for name in ("form", "form_preview", "embed"):
            response = stranger.post(reverse(f"integrations:{name}", args=[form.pk]), {})
            assert response.status_code == 404
        assert _stored_form(form) == form_json(DEFAULT_FORM)

    def test_needs_the_csrf_token(self) -> None:
        form = FormIntegrationFactory.create()
        client = Client(enforce_csrf_checks=True)
        client.force_login(MembershipFactory.create(workspace=form.board.workspace).user)

        for name in ("form", "embed"):
            response = client.post(reverse(f"integrations:{name}", args=[form.pk]), {})
            assert response.status_code == 403


@pytest.mark.integration
@pytest.mark.django_db
class TestShareTab:
    def test_shows_the_link_the_iframe_and_how_spam_is_blocked(self) -> None:
        form = FormIntegrationFactory.create()

        page = _text(_member_of(form).get(_detail(form, "share")))

        link = f"http://testserver/f/{form.public_id}/"
        assert re.search(rf'id="form-link"[^>]*value="{re.escape(link)}"', page)
        assert f"&lt;iframe src=&quot;{link}?embed=1&quot;" in page
        assert 'data-copy="form-link"' in page
        assert 'data-copy="form-embed"' in page
        assert "How Symban blocks spam" in page
        assert "5 requests per 10 minutes" in page
        assert "at most 100 an hour" in page

    def test_saves_the_sites_allowed_to_embed_it(self) -> None:
        form = FormIntegrationFactory.create()

        response = _member_of(form).post(
            reverse("integrations:embed", args=[form.pk]),
            {"embed_origins": "https://acme.com/\n\n  https://help.acme.com  \n"},
        )

        assert response.status_code == 302
        assert response["Location"] == _detail(form, "share")
        assert _stored_form(form)["embed_origins"] == ["https://acme.com", "https://help.acme.com"]
        page = _text(_member_of(form).get(_detail(form, "share")))
        assert "https://acme.com\nhttps://help.acme.com</textarea>" in page

    def test_a_bad_site_comes_back_with_the_error_and_what_was_typed(self) -> None:
        form = FormIntegrationFactory.create()

        response = _member_of(form).post(
            reverse("integrations:embed", args=[form.pk]), {"embed_origins": "acme.com/*"}
        )

        page = _text(response)
        assert response.status_code == 422
        assert "acme.com/* is not a site like https://example.com." in page
        assert "acme.com/*</textarea>" in page
        assert _stored_form(form)["embed_origins"] == []


@pytest.mark.integration
@pytest.mark.django_db
class TestFormDeliveriesTab:
    def test_counts_the_sendings_turned_away_in_the_last_24_hours(self) -> None:
        form = FormIntegrationFactory.create()
        for reason in (BlockedReason.SPAM_CHECK, BlockedReason.SPAM_CHECK, BlockedReason.TOO_MANY):
            ratelimit_gateway.count_blocked(form.public_id, reason, timezone.now())

        page = _text(_member_of(form).get(_detail(form, "deliveries")))

        assert (
            "Blocked in the last 24 h: 2 failed the spam check · 1 too many from one connection"
            in page
        )

    def test_says_so_when_the_counters_cannot_be_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Redis down: an external dependency, mocked at its gateway.
        def unavailable(*args: object) -> None:
            raise RateLimitUnavailable()

        monkeypatch.setattr(ratelimit_gateway, "blocked_since", unavailable)
        form = FormIntegrationFactory.create()

        page = _text(_member_of(form).get(_detail(form, "deliveries")))

        assert "The count of blocked requests is not available right now." in page

    def test_a_webhook_shows_no_blocked_line(self) -> None:
        hook = IntegrationFactory.create()

        page = _text(_member_of(hook).get(_detail(hook, "deliveries")))

        assert "Blocked in the last 24 h" not in page


@pytest.mark.integration
@pytest.mark.django_db
class TestNeedsSpamCheck:
    def test_explains_the_missing_turnstile_keys_and_still_turns_off(self, settings: Any) -> None:
        settings.TURNSTILE_SITE_KEY = ""
        form = FormIntegrationFactory.create()

        page = _text(_member_of(form).get(_detail(form)))

        assert "Needs spam check</span>" in page
        assert "TURNSTILE_SITE_KEY" in page
        assert "TURNSTILE_SECRET_KEY" in page
        assert re.search(r'name="enabled" value="0">\s*<button[^>]*>Turn off</button>', page)

    def test_turning_it_off_comes_back_to_its_own_page(self) -> None:
        form = FormIntegrationFactory.create()

        response = _member_of(form).post(
            reverse("integrations:set_enabled", args=[form.pk]), {"enabled": "0"}
        )

        form.refresh_from_db()
        assert form.enabled is False
        assert response["Location"] == _detail(form)
