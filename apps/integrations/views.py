import json
import logging
from dataclasses import asdict
from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse, QueryDict
from django.http.request import split_domain_port
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import escape
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.agents.domain.exceptions import AgentError, AgentNotFound
from apps.agents.usecases import check_reach, list_agent_cards
from apps.boards.domain.exceptions import BoardError, BoardNotFound, ColumnNotFound
from apps.boards.usecases import get_board, list_boards, list_columns
from apps.integrations.domain.deliveries import IncomingDelivery, IngestOutcome
from apps.integrations.domain.edits import (
    AssigneeChange,
    CloseColumnChange,
    parse_integration_edit,
)
from apps.integrations.domain.email import (
    EmailSettings,
    address_slug,
    email_address,
    offers_allow_sender,
    parse_email,
)
from apps.integrations.domain.email_content import MAX_ATTACHMENTS
from apps.integrations.domain.entities import Preset, Verification, integration_status
from apps.integrations.domain.exceptions import (
    DeliveryNotJson,
    DeliveryRefused,
    DeliveryTooLarge,
    EmailReceivingOff,
    FormClosed,
    FormFromAnotherSite,
    FormNotFound,
    FormNotReady,
    FormPageExpired,
    FormRefused,
    FormTooLarge,
    HookNotFound,
    HookOff,
    IntegrationError,
    IntegrationNotFound,
    InvalidFormAnswers,
    InvalidInboundEmail,
    NoSenderToAllow,
    NotAnEmailIntegration,
    SignatureMismatch,
    SpamCheckFailed,
    SpamCheckUnavailable,
    TooManyDeliveries,
    TooManySendings,
)
from apps.integrations.domain.form_sending import (
    FORM_LIMIT,
    SENDER_LIMIT,
    BlockedReason,
    FormSending,
    FormState,
    client_ip,
    extra_name,
)
from apps.integrations.domain.public_form import (
    ANSWER_LIMITS,
    FieldKind,
    PublicForm,
    form_json,
    parse_form,
    parse_form_edit,
    sample_answers,
)
from apps.integrations.domain.rules import Action, events_of
from apps.integrations.domain.verification import PRESET_SIGNING
from apps.integrations.forms import (
    KIND_LABELS,
    MOVE_CHOICE_PREFIX,
    TOOL_PRESETS,
    AllowSenderForm,
    EmailRulesForm,
    EmailSendersForm,
    EnabledForm,
    FormConfigForm,
    MappingForm,
    NewIntegrationForm,
    PastedSecretForm,
    RenameForm,
    RulesForm,
    SecretForm,
    embed_origins,
    form_post,
    rule_choice,
    typed_form,
    with_new_field,
    without_field,
)
from apps.integrations.usecases import (
    allow_sender,
    count_blocked_sendings,
    create_integration,
    email_receiving_on,
    generate_integration_secret,
    get_integration,
    ingest_delivery,
    issue_email_address,
    list_integration_deliveries,
    list_integrations,
    open_form,
    paste_integration_secret,
    preview_integration,
    receive_email,
    send_form,
    set_integration_enabled,
    update_integration,
)
from apps.integrations.usecases.open_form import OpenedForm
from apps.tasks.domain.attachments import MCP_MAX_BYTES
from core import spam_check
from core.ids import parse_positive_id
from core.last_board import last_board_id
from core.reach import check_form_ids
from core.workspace import current_actor, current_workspace_id, reachable_board_ids

if TYPE_CHECKING:
    from apps.boards.models import Board
    from apps.integrations.models import Integration, IntegrationDelivery

logger = logging.getLogger(__name__)

_STATUS: dict[type[DeliveryRefused], int] = {
    EmailReceivingOff: 404,
    InvalidInboundEmail: 400,
    HookNotFound: 404,
    HookOff: 410,
    DeliveryTooLarge: 413,
    DeliveryNotJson: 415,
    TooManyDeliveries: 429,
    SignatureMismatch: 401,
}


# CSRF-exempt: a provider (Sentry, GitHub...) posts with no session and no
# CSRF cookie. Each delivery authenticates instead by the HMAC signature of
# its body or its bearer token, checked in constant time before anything is
# applied (ADR-002, CLAUDE.md "Obvious security"). Public: no person signs in.
@csrf_exempt
@login_not_required
@require_POST
def hook_view(request: HttpRequest, public_id: str) -> HttpResponse:
    """The inbound webhook of an integration (K134.3): 202 accepted (the
    worker applies it), 200 duplicate, or the refusal's status with our own
    message. The body is read only after the checks that need none, and
    is never logged."""
    incoming = IncomingDelivery(
        content_type=request.META.get("CONTENT_TYPE", ""),
        content_length=_content_length(request),
        headers=request.headers,
    )
    try:
        outcome = ingest_delivery.execute(public_id, incoming, lambda: request.body)
    except DeliveryRefused as refused:
        response = JsonResponse({"error": str(refused)}, status=_STATUS[type(refused)])
        if isinstance(refused, TooManyDeliveries):
            response["Retry-After"] = str(refused.retry_after)
        return response
    if outcome is IngestOutcome.DUPLICATE:
        return JsonResponse({"status": outcome.value}, status=200)
    return JsonResponse({"status": outcome.value}, status=202)


# CSRF-exempt: Resend posts with no session and no CSRF cookie. Each
# request authenticates instead by its Svix signature (svix-id, -timestamp
# and -signature over the raw body, keyed with RESEND_INBOUND_WEBHOOK_SECRET,
# at most five minutes old), checked in constant time before anything is
# recorded (K136, CLAUDE.md "Obvious security"). Public: no person signs in.
@csrf_exempt
@login_not_required
@require_POST
def email_hook_view(request: HttpRequest) -> HttpResponse:
    """Resend Inbound's webhook (K136): 200 once the email's deliveries are
    recorded (also when an integration refused it, so Resend does not
    retry), or the refusal's status with our own message. Nothing of the
    email (addresses, subject, body) is logged."""
    incoming = IncomingDelivery(
        content_type=request.META.get("CONTENT_TYPE", ""),
        content_length=_content_length(request),
        headers=request.headers,
    )
    try:
        outcome = receive_email.execute(incoming, lambda: request.body)
    except DeliveryRefused as refused:
        return JsonResponse({"error": str(refused)}, status=_STATUS[type(refused)])
    if outcome.unmatched:
        logger.info("email_hook: %d recipient(s) matched no integration.", outcome.unmatched)
    return JsonResponse(asdict(outcome))


# ---------------------------------------------------------------------------
# The public form's page (K135.2, ADR-003): anyone with the link, no
# session. Thin: open_form and send_form decide; this maps their outcome to
# a state of the page and an HTTP status.

# What each refusal shows, and its status. The answers stay on the page
# (keep) unless the request was not the page's own.
_FORM_REFUSALS: dict[type[FormRefused], tuple[int, bool]] = {
    # Switched off (or its keys removed) between open_form and send_form.
    FormNotFound: (404, False),
    FormClosed: (410, False),
    FormNotReady: (503, False),
    FormTooLarge: (413, False),
    FormFromAnotherSite: (403, False),
    TooManySendings: (429, True),
    FormPageExpired: (422, True),
    SpamCheckFailed: (422, True),
    SpamCheckUnavailable: (503, True),
}
_FORM_STATES = {
    FormState.CLOSED: ("closed", 410),
    FormState.NOT_READY: ("not_ready", 503),
}


# CSRF-exempt: the page is often shown in another site's iframe, where
# Safari blocks the CSRF cookie, and no session exists to protect. The
# POST proves it comes from a page we served for this form instead: a
# signed, timestamped submission token (form_token_gateway), an Origin
# header that must be this site's, and Cloudflare Turnstile checked on the
# server (ADR-003; CLAUDE.md, "Obvious security"). Framing is allowed only
# to the form's listed sites (frame-ancestors), hence xframe_options_exempt.
@csrf_exempt
@xframe_options_exempt
@login_not_required
@never_cache
@require_http_methods(["GET", "POST"])
def public_form_view(request: HttpRequest, public_id: str) -> HttpResponse:
    """GET shows the form; POST sends it and shows "Request sent", or the
    form again with what went wrong. Every response says which sites may
    frame it. Nothing typed is logged."""
    try:
        opened = open_form.execute(public_id)
    except FormNotFound:
        return _form_page(request, None, {"state": "not_found"}, status=404)
    if opened.state in _FORM_STATES:
        state, status = _FORM_STATES[opened.state]
        return _form_page(request, opened.form, {"state": state}, status=status)
    if request.method == "GET":
        return _form_page(request, opened.form, _form_context(opened))
    try:
        send_form.execute(public_id, _form_sending(request))
    except InvalidFormAnswers as wrong:
        context = _form_context(opened, request.POST, wrong.errors)
        return _form_page(request, opened.form, context, status=422)
    except FormRefused as refused:
        status, keep = _FORM_REFUSALS[type(refused)]
        # A failed spam check shows by the widget; the rest above the form.
        errors = {"captcha": str(refused)} if isinstance(refused, SpamCheckFailed) else {}
        banner = "" if errors else str(refused)
        context = _form_context(opened, request.POST if keep else None, errors, banner=banner)
        return _form_page(request, opened.form, context, status=status)
    return _form_page(request, opened.form, {"state": "sent"})


def _form_sending(request: HttpRequest) -> FormSending:
    forwarded = request.META.get(settings.CLIENT_IP_HEADER, "") if settings.CLIENT_IP_HEADER else ""
    host = request.get_host()
    return FormSending(
        origin=request.headers.get("Origin"),
        own_origin=f"{request.scheme}://{host}",
        hostname=split_domain_port(host)[0],
        client_ip=client_ip(forwarded, request.META.get("REMOTE_ADDR", "")),
        content_length=_content_length(request),
        read=lambda: form_post(request.POST),
    )


def _form_context(
    opened: OpenedForm,
    values: QueryDict | None = None,
    errors: dict[str, str] | None = None,
    *,
    banner: str = "",
) -> dict[str, object]:
    """The form's fields with what was typed and each one's error (the
    extras' errors are keyed by their label), and the page's token."""
    form, typed, errors = opened.form, values or QueryDict(), errors or {}
    named = [("subject", form.subject), ("details", form.details), ("email", form.email)]
    named += [(extra_name(index), field) for index, field in enumerate(form.extras)]
    fields = [
        {
            "name": name,
            "label": field.label,
            "kind": field.kind.value,
            "required": field.required,
            "options": field.options,
            "value": typed.get(name, ""),
            "maxlength": ANSWER_LIMITS[field.kind],
            "error": errors.get(name if index < 3 else field.label, ""),
            "autofocus": False,
        }
        for index, (name, field) in enumerate(named)
    ]
    wrong = [field for field in fields if field["error"]]
    if wrong:
        # The first field to fix takes the focus (K140 prototype).
        wrong[0]["autofocus"] = True
    field_errors = len(wrong)
    return {
        "state": "form",
        "fields": fields,
        "field_errors": field_errors,
        "captcha_error": errors.get("captcha", ""),
        "banner": banner,
        "token": opened.token,
        "site_key": spam_check.site_key(),
    }


def _form_page(
    request: HttpRequest,
    form: PublicForm | None,
    context: dict[str, object],
    *,
    status: int = 200,
) -> HttpResponse:
    embed = request.GET.get("embed") == "1"
    response = render(
        request,
        "integrations/public_form.html",
        {**context, "form": form, "embed": embed, "action": request.get_full_path()},
        status=status,
    )
    origins = form.embed_origins if form is not None else ()
    response["Content-Security-Policy"] = "frame-ancestors " + (
        " ".join(origins) if origins else "'none'"
    )
    return response


def _content_length(request: HttpRequest) -> int | None:
    """The declared length, None when absent or not a number (the body read
    is then capped by the server, and checked after)."""
    try:
        return int(request.META.get("CONTENT_LENGTH") or "")
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# The Integrations area (K134.5; its own page since K140, the public form's
# tabs since K135.3): thin views over the use cases the MCP tools call.
# Setting the secret is UI-only
# (ADR-001, "Integration secrets"): the page that shows a generated one is
# never_cache, and it is never put in the session nor shown again.

# What the page calls each preset, and the letters of its badge.
PRESETS: dict[Preset, tuple[str, str, str]] = {
    Preset.SENTRY: ("Sentry", "S", "Issue alerts"),
    Preset.GITHUB_ISSUES: ("GitHub Issues", "GH", "Issue events"),
    Preset.TYPEFORM: ("Typeform", "T", "Form responses"),
    Preset.TALLY: ("Tally", "Ta", "Form responses"),
    Preset.GENERIC_JSON: ("Generic JSON", "{ }", "Any tool"),
    Preset.FORM: ("Public form", "F", "Anyone with the link"),
    Preset.EMAIL: ("Email", "@", "An email address"),
    Preset.SIGNUPS: ("Sign-ups", "+", "Sign-ups to this Symban"),
}
# What each row and page says the integration is (K140 prototype, screen 2);
# a webhook also names its tool.
SUMMARIES = {
    Preset.FORM: "Form · anyone with the link",
    Preset.EMAIL: "Email",
    Preset.SIGNUPS: "Sign-ups to this Symban",
}
STATUS_LABELS = {
    "on": "On",
    "needs_secret": "Needs secret",  # pragma: allowlist secret
    "needs_spam_check": "Needs spam check",
    "needs_address": "Needs address",
    "off": "Off",
}
TABS = (
    ("connect", "Connect"),
    ("mapping", "Mapping"),
    ("rules", "Rules"),
    ("deliveries", "Deliveries"),
)
FORM_TABS = (("form", "Form"), ("share", "Share"), ("deliveries", "Deliveries"))
# Sign-ups (K321) come from this instance: no URL nor secret to connect.
SIGNUPS_TABS = (("mapping", "Mapping"), ("rules", "Rules"), ("deliveries", "Deliveries"))
# An email integration (K136.3, K140 prototype screen 4, with no quota:
# approval #55).
EMAIL_TABS = (
    ("address", "Address"),
    ("senders", "Senders"),
    ("rules", "Rules"),
    ("deliveries", "Deliveries"),
)
_PRESET_TABS = {Preset.EMAIL: EMAIL_TABS, Preset.FORM: FORM_TABS, Preset.SIGNUPS: SIGNUPS_TABS}
ACTION_LABELS = {
    Action.CREATE: "Create a task",
    Action.COMMENT: "Comment on its task",
    Action.CLOSE: "Move its task to the closing column",
    Action.REOPEN: "Reopen its task",
    Action.IGNORE: "Ignore",
}
# The errors a person can cause from this page, shown in its own words.
PAGE_ERRORS = (IntegrationError, BoardError, AgentError)


def _preset(preset: str) -> dict[str, str]:
    name, badge, kind = PRESETS[Preset(preset)]
    summary = SUMMARIES.get(Preset(preset), f"Webhook · {name}")
    return {"value": preset, "name": name, "badge": badge, "kind": kind, "summary": summary}


def _status(integration: "Integration") -> dict[str, str]:
    status = integration_status(
        enabled=integration.enabled,
        preset=Preset(integration.preset),
        has_secret=bool(integration.verification or integration.address_token),
        spam_check_ready=spam_check.ready(),
    ).value
    return {"value": status, "label": STATUS_LABELS[status]}


def _detail_url(integration: "Integration", tab: str = "") -> str:
    """An integration's page, in its board's settings (K418)."""
    url = reverse("integrations:detail", args=[integration.board_id, integration.pk])
    return f"{url}?tab={tab}" if tab else url


def _list_url(board_id: int) -> str:
    return reverse("integrations:board", args=[board_id])


def _integration_or_404(request: HttpRequest, integration_id: int) -> "Integration":
    try:
        return get_integration.execute(current_workspace_id(request), integration_id)
    except IntegrationNotFound as exc:
        raise Http404(str(exc)) from exc


def _board_or_404(workspace_id: int, board_id: int) -> "Board":
    try:
        return get_board.execute(workspace_id, board_id)
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc


def _list_page(
    request: HttpRequest,
    board_id: int,
    context: dict[str, object] | None = None,
    status: int = 200,
) -> HttpResponse:
    """A board's integrations in its settings (K418, K409.4), each row a
    link to its page with On/Off one click away. "New integration" opens a
    modal; ?new opens it without JS, and so does an error (422, what was
    typed kept). Its column is one of this board's."""
    context = dict(context or {})
    workspace_id = current_workspace_id(request)
    board = _board_or_404(workspace_id, board_id)
    integrations = list_integrations.execute(workspace_id, board_id, within={board_id})
    context.update(
        board=board,
        section="integrations",
        rows=[(i, _preset(i.preset), _status(i)) for i in integrations],
        columns=list_columns.execute(workspace_id, board_id),
        presets=[_preset(p.value) for p in TOOL_PRESETS],
    )
    context.setdefault("open_dialog", "new" in request.GET)
    context.setdefault(
        "form_data", {"kind": "tool", "preset": Preset.SENTRY.value, "name": "Sentry"}
    )
    return render(request, "integrations/board_integrations.html", context, status=status)


@require_GET
def integrations_view(request: HttpRequest) -> HttpResponse:
    """The workspace's Integrations area before K418: integrations live in
    their board's settings. It opens the board asked for (?board=<id>), else
    the board last opened in this browser, else the first one the person
    opens; never a board out of their reach. A 302: the target depends on
    who asks. ?new keeps the New integration modal open."""
    workspace_id = current_workspace_id(request)
    reachable = [
        b.id for b in list_boards.execute(workspace_id, within=reachable_board_ids(request))
    ]
    wanted = (parse_positive_id(request.GET.get("board", "")), last_board_id(request))
    target = next((b for b in wanted if b in reachable), reachable[0] if reachable else None)
    if target is None:
        messages.info(request, "Create a board first: an integration creates tasks on a board.")
        return redirect("core:my_boards")
    return redirect(_list_url(target) + ("?new=1" if "new" in request.GET else ""))


@require_GET
def old_integration_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """An integration's page before K418, at /integrations/<id>/: it moved
    under its board, which never changes, so a 301. One out of reach is
    404 before this view (core/reach.py), never a redirect."""
    integration = _integration_or_404(request, integration_id)
    query = request.GET.urlencode()
    return redirect(_detail_url(integration) + (f"?{query}" if query else ""), permanent=True)


@never_cache
@require_http_methods(["GET", "POST"])
def board_integrations_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """A board's Integrations (K418); a POST is its New integration,
    through the use case of the MCP create_integration tool."""
    if request.method == "GET":
        return _list_page(request, board_id)
    form = NewIntegrationForm(request.POST)
    typed: dict[str, object] = {
        "kind": request.POST.get("kind") or "tool",
        "preset": request.POST.get("preset"),
        "name": request.POST.get("name", ""),
    }
    if not form.is_valid():
        error = "Choose what sends the requests and the column new tasks go to."
        return _list_page(request, board_id, _new_error(error, typed), status=422)
    workspace_id = current_workspace_id(request)
    column_id = form.cleaned_data["column_id"]
    try:
        # One of this board's columns: the page offers no other.
        if column_id not in {c.pk for c in list_columns.execute(workspace_id, board_id)}:
            raise ColumnNotFound()
        integration = create_integration.execute(
            workspace_id,
            column_id,
            form.cleaned_data["name"],
            form.cleaned_data["preset"],
            actor=current_actor(request),
        )
    except PAGE_ERRORS as exc:
        typed["column_id"] = column_id
        return _list_page(request, board_id, _new_error(str(exc), typed), status=422)
    if integration.preset == Preset.FORM:
        messages.success(request, f"{integration.name} created. Edit its fields, then share it.")
        return redirect(_detail_url(integration, "form"))
    if integration.preset == Preset.EMAIL:
        messages.success(
            request, f"{integration.name} created. Create its address, then choose who can send."
        )
        return redirect(_detail_url(integration, "address"))
    messages.success(request, f"{integration.name} created. Set its secret to turn it on.")
    return redirect(_detail_url(integration, "connect"))


def _new_error(error: str, typed: dict[str, object]) -> dict[str, object]:
    return {"new_error": error, "form_data": typed, "open_dialog": True}


@sensitive_variables("context")
def _detail_page(
    request: HttpRequest,
    integration: "Integration",
    tab: str,
    context: dict[str, object] | None = None,
    status: int = 200,
) -> HttpResponse:
    """One integration in its preset's tabs (_tabs). The tabs are links
    (?tab=), so each works without JS; only the current one is read."""
    context = dict(context or {})
    context.update(
        # K418: in its board's settings, under Integrations.
        board=integration.board,
        section="integrations",
        subpage=True,
        integration=integration,
        preset=_preset(integration.preset),
        status=_status(integration),
        tab=tab,
        tabs=_tabs(integration),
    )
    context.setdefault("rename_value", integration.name)
    workspace_id = current_workspace_id(request)
    if integration.preset == Preset.EMAIL:
        tab_context = _email_tab_context(request, workspace_id, integration, tab)
    elif tab == "connect":
        tab_context = _connect_context(request, integration)
    elif tab == "mapping":
        tab_context = _mapping_context(workspace_id, integration, context.get("values"))
    elif tab == "rules":
        tab_context = _rules_context(workspace_id, integration)
    elif tab == "form":
        tab_context = _form_tab_context(workspace_id, integration, context.get("form_values"))
    elif tab == "share":
        tab_context = _share_context(request, integration)
    else:
        tab_context = _deliveries_context(workspace_id, integration)
    # What the caller gives (an error, a fresh secret) wins over the defaults.
    context = {**tab_context, **context}
    return render(request, "integrations/integration.html", context, status=status)


def _connect_context(request: HttpRequest, integration: "Integration") -> dict[str, object]:
    preset = Preset(integration.preset)
    return {
        "hook_url": request.build_absolute_uri(
            reverse("integrations:hook", args=[integration.public_id])
        ),
        "signing": PRESET_SIGNING[preset],
        "has_secret": integration.verification != "",
        "is_token": integration.verification == Verification.TOKEN.value,
        # Sentry signs with its own Client Secret: the person pastes it.
        "pastes_secret": preset is Preset.SENTRY,
        # Only the generic preset can send a bearer token instead of signing.
        "takes_token": preset is Preset.GENERIC_JSON,
        "confirm_rotate": request.GET.get("confirm") == "rotate",
    }


def _mapping_context(
    workspace_id: int, integration: "Integration", typed: object
) -> dict[str, object]:
    """The Mapping tab with what was typed (a preview, an error), or with
    the stored mapping and the preset's example delivery."""
    values: dict[str, object] = (
        typed
        if isinstance(typed, dict)
        else {
            "title_template": integration.title_template,
            "description_template": integration.description_template,
            "group_by_template": integration.group_by_template,
            "assignee_agent_id": integration.assignee_agent_id,
            "sample": render_to_string(f"integrations/samples/{integration.preset}.json").strip(),
        }
    )
    agents = [
        card
        for card in list_agent_cards.execute(workspace_id)
        if card.board_id == integration.board_id and card.archived_at is None
    ]
    return {"values": values, "agents": agents, **_preview(workspace_id, integration, values)}


def _preview(
    workspace_id: int, integration: "Integration", values: dict[str, object]
) -> dict[str, object]:
    try:
        return {
            "preview": preview_integration.execute(
                workspace_id,
                integration.pk,
                str(values["sample"] or ""),
                title_template=str(values["title_template"]),
                description_template=str(values["description_template"]),
                group_by_template=str(values["group_by_template"]),
            )
        }
    except IntegrationError as exc:
        return {"preview_error": str(exc)}


def _rule_events(integration: "Integration") -> tuple[str, ...]:
    """The action values the Rules tab lists: the preset's, then any the
    integration added; none for deliveries without an action (a preset
    without one, generic JSON without an Event field, K326.4)."""
    events = events_of(Preset(integration.preset), integration.action_path)
    if not events.action_path:
        return ()
    return tuple(dict.fromkeys([*events.default_rules, *integration.action_rules]))


def _has_event_field(integration: "Integration") -> bool:
    return integration.preset == Preset.GENERIC_JSON


def _rules_context(workspace_id: int, integration: "Integration") -> dict[str, object]:
    columns = list_columns.execute(workspace_id, integration.board_id)
    return {
        "rules": [
            (event, rule_choice(integration.action_rules.get(event, Action.IGNORE.value)))
            for event in _rule_events(integration)
        ],
        "actions": [(action.value, label) for action, label in ACTION_LABELS.items()],
        # Move to column (K326.4): one choice per column of the board.
        "moves": [(f"{MOVE_CHOICE_PREFIX}{column.pk}", column.name) for column in columns],
        "columns": columns,
        "event_field": _has_event_field(integration),
    }


def _tabs(integration: "Integration") -> tuple[tuple[str, str], ...]:
    return _PRESET_TABS.get(Preset(integration.preset), TABS)


def _known_tab(integration: "Integration", tab: str) -> str:
    """The tab, or the preset's first one for a tab it does not have."""
    tabs = _tabs(integration)
    return tab if tab in dict(tabs) else tabs[0][0]


@require_GET
def integration_view(request: HttpRequest, board_id: int, integration_id: int) -> HttpResponse:
    """?rename opens the header's rename field without JS (K153). `board_id`,
    from the URL (K418), must be the integration's board: another one is 404."""
    integration = _integration_or_404(request, integration_id)
    if integration.board_id != board_id:
        raise Http404("No such integration on this board.")
    tab = _known_tab(integration, request.GET.get("tab", ""))
    return _detail_page(request, integration, tab, {"renaming": "rename" in request.GET})


@sensitive_variables("raw", "context")
@never_cache
@require_POST
def generate_secret_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """Generate (or rotate) the secret and show it this once, in the
    response itself: no redirect, no session, no-store."""
    form = SecretForm(request.POST)
    verification = form.cleaned_data["verification"] if form.is_valid() else Verification.HMAC.value
    workspace_id = current_workspace_id(request)
    try:
        raw = generate_integration_secret.execute(
            workspace_id, integration_id, verification, actor=current_actor(request)
        )
    except IntegrationNotFound as exc:
        raise Http404(str(exc)) from exc
    integration = get_integration.execute(workspace_id, integration_id)
    return _detail_page(request, integration, "connect", {"fresh_secret": raw})


@sensitive_post_parameters("secret")
@require_POST
def paste_secret_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    integration = _integration_or_404(request, integration_id)
    form = PastedSecretForm(request.POST)
    form.is_valid()  # One optional text field: the use case says what is wrong.
    try:
        paste_integration_secret.execute(
            integration.board.workspace_id,
            integration_id,
            form.cleaned_data.get("secret", ""),
            actor=current_actor(request),
        )
    except IntegrationNotFound as exc:
        raise Http404(str(exc)) from exc
    except IntegrationError as exc:
        # Replacing a secret is done in the confirmation: reopen it there.
        context: dict[str, object] = {
            "secret_error": str(exc),
            "confirm_rotate": integration.verification != "",
        }
        return _detail_page(request, integration, "connect", context, 422)
    messages.success(request, "Secret saved.")
    return redirect(_detail_url(integration, "connect"))


@require_POST
def email_address_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """Create or change an email integration's address (K136): UI-only, the
    token is its credential (ADR-001, "Integration secrets")."""
    try:
        issue_email_address.execute(
            current_workspace_id(request), integration_id, actor=current_actor(request)
        )
    except (IntegrationNotFound, NotAnEmailIntegration) as exc:
        raise Http404(str(exc)) from exc
    messages.success(request, "Address ready: email it to make tasks.")
    return redirect(_detail_url(_integration_or_404(request, integration_id), "address"))


@require_POST
def rename_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """Rename an integration from its header (K153), any preset, through
    update_integration like the MCP tool. A blank or taken name comes back
    with the field open and the error (422); then back to the same tab."""
    integration = _integration_or_404(request, integration_id)
    form = RenameForm(request.POST)
    form.is_valid()  # Two optional text fields: the use case checks the name.
    typed = form.cleaned_data.get("name", "")
    tab = _known_tab(integration, form.cleaned_data.get("tab", ""))
    old_name = integration.name
    try:
        result = update_integration.execute(
            integration.board.workspace_id,
            integration_id,
            parse_integration_edit(name=typed),
            actor=current_actor(request),
        )
    except PAGE_ERRORS as exc:
        context = {"renaming": True, "rename_value": typed, "rename_error": str(exc)}
        return _detail_page(request, integration, tab, context, 422)
    if result.changed:
        messages.success(request, _renamed(old_name, result.integration))
    return redirect(_detail_url(integration, tab))


def _address_of(integration: "Integration") -> str:
    """An email integration's address as its page shows it; "" without one."""
    token = integration.address_token
    return email_address(integration.name, token) if token else ""


def _renamed(old_name: str, integration: "Integration") -> str:
    """Only the token of an address is looked up, so the address with the
    old name keeps working: say so, the address never changes by itself.
    Never the token: messages may travel in a cookie."""
    old, new = address_slug(old_name), address_slug(integration.name)
    if not integration.address_token or old == new:
        return "Integration renamed."
    return (
        f"Integration renamed. Its address now starts with {new}-; "
        f"the one starting with {old}- keeps working."
    )


@require_POST
def set_enabled_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    form = EnabledForm(request.POST)
    if not form.is_valid():
        return redirect(_detail_url(_integration_or_404(request, integration_id), "connect"))
    try:
        result = set_integration_enabled.execute(
            current_workspace_id(request),
            integration_id,
            form.cleaned_data["enabled"],
            actor=current_actor(request),
        )
    except IntegrationNotFound as exc:
        raise Http404(str(exc)) from exc
    on = result.integration.enabled
    messages.success(request, "Turned on." if on else "Turned off: deliveries are refused.")
    if form.cleaned_data["view"] == "list":
        return redirect(_list_url(result.integration.board_id))
    # Its first tab: Connect for a webhook, Form for a form, Address for email.
    return redirect(_detail_url(result.integration))


def _typed_mapping(request: HttpRequest) -> tuple[MappingForm, dict[str, object]]:
    form = MappingForm(request.POST)
    form.is_valid()  # Every field is optional text but the assignee id.
    values = {
        name: form.cleaned_data.get(name) or ""
        for name in ("title_template", "description_template", "group_by_template", "sample")
    }
    values["assignee_agent_id"] = form.cleaned_data.get("assignee_agent_id")
    return form, values


@require_POST
def mapping_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    integration = _integration_or_404(request, integration_id)
    form, values = _typed_mapping(request)
    try:
        assignee = form.cleaned_data.get("assignee_agent_id")
        check_form_ids(request, check_reach.agent, assignee, lambda _: AgentNotFound())
        edit = parse_integration_edit(
            title_template=str(values["title_template"]),
            description_template=str(values["description_template"]),
            group_by_template=str(values["group_by_template"]),
            assignee=AssigneeChange(assignee),
        )
        update_integration.execute(
            integration.board.workspace_id, integration_id, edit, actor=current_actor(request)
        )
    except PAGE_ERRORS as exc:
        context: dict[str, object] = {"values": values, "mapping_error": str(exc)}
        return _detail_page(request, integration, "mapping", context, 422)
    messages.success(request, "Mapping saved.")
    return redirect(_detail_url(integration, "mapping"))


@require_POST
def preview_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """The live preview (htmx, on every edit of the Mapping tab), or the
    whole tab with it for the Preview button without JS. Changes nothing."""
    integration = _integration_or_404(request, integration_id)
    _, values = _typed_mapping(request)
    if request.headers.get("HX-Request"):
        context = {
            "integration": integration,
            **_preview(integration.board.workspace_id, integration, values),
        }
        return render(request, "integrations/_preview.html", context)
    return _detail_page(request, integration, "mapping", {"values": values})


@require_POST
def rules_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    integration = _integration_or_404(request, integration_id)
    events = _rule_events(integration)
    event_field = _has_event_field(integration)
    columns = list_columns.execute(integration.board.workspace_id, integration.board_id)
    form = RulesForm(
        request.POST, events, [column.pk for column in columns], event_field=event_field
    )
    if not form.is_valid():
        error = "Choose where new tasks go and what each delivery does."
        context: dict[str, object] = {"rules_error": error}
        return _detail_page(request, integration, "rules", context, 422)
    try:
        edit = parse_integration_edit(
            column_id=form.cleaned_data["column_id"],
            on_grouped_done=form.cleaned_data["on_grouped_done"],
            action_path=form.cleaned_data["action_path"] if event_field else None,
            action_rules=form.action_rules() if events or event_field else None,
            close_column=CloseColumnChange(form.cleaned_data["close_column_id"])
            if events
            else None,
        )
        update_integration.execute(
            integration.board.workspace_id, integration_id, edit, actor=current_actor(request)
        )
    except PAGE_ERRORS as exc:
        return _detail_page(request, integration, "rules", {"rules_error": str(exc)}, 422)
    messages.success(request, "Rules saved.")
    return redirect(_detail_url(integration, "rules"))


def _deliveries_context(workspace_id: int, integration: "Integration") -> dict[str, object]:
    """The deliveries of the last 7 days and, for a public form, the
    sendings turned away in the last 24 h (they leave no delivery)."""
    deliveries = list_integration_deliveries.execute(workspace_id, integration.pk)
    context: dict[str, object] = {"rows": [{"delivery": d} for d in deliveries]}
    if integration.preset == Preset.FORM:
        blocked = count_blocked_sendings.execute(workspace_id, integration.pk)
        context["is_form"] = True
        context["blocked"] = (
            None
            if blocked is None
            else {
                "spam_check": blocked[BlockedReason.SPAM_CHECK],
                "too_many": blocked[BlockedReason.TOO_MANY],
            }
        )
    return context


# ---------------------------------------------------------------------------
# A public form's Form and Share tabs (K135.3, K140 prototype screen 2):
# update_integration saves (the MCP tool's use case), preview_integration
# previews what is typed, unsaved.

_KIND_NAMES = {kind.value: label for kind, label in KIND_LABELS.items()}
_FIXED_FIELDS = (
    ("subject", FieldKind.SHORT_TEXT, "Task title"),
    ("details", FieldKind.LONG_TEXT, "Description"),
    ("email", FieldKind.EMAIL, "Reply-to"),
)


def _form_or_404(request: HttpRequest, integration_id: int) -> "Integration":
    integration = _integration_or_404(request, integration_id)
    if integration.preset != Preset.FORM:
        raise Http404("Not a public form.")
    return integration


def _form_tab_context(
    workspace_id: int, integration: "Integration", typed: object
) -> dict[str, object]:
    """The Form tab with what was typed (an error, a preview), or with the
    stored form."""
    values = typed if isinstance(typed, dict) else form_json(parse_form(integration.form))
    return {
        "form_values": values,
        "fixed_fields": _fixed_fields(values),
        "extra_fields": _extra_fields(values),
        "field_kinds": list(_KIND_NAMES.items()),
        "columns": list_columns.execute(workspace_id, integration.board_id),
        **_form_preview(workspace_id, integration, values),
    }


def _fixed_fields(values: dict[str, object]) -> list[dict[str, object]]:
    rows = []
    for key, kind, becomes in _FIXED_FIELDS:
        field = values.get(key)
        typed = field if isinstance(field, dict) else {}
        rows.append(
            {
                "key": key,
                "label": typed.get("label", ""),
                "required": typed.get("required", False),
                "kind_label": KIND_LABELS[kind],
                "becomes": becomes,
            }
        )
    return rows


def _extra_fields(values: dict[str, object]) -> list[dict[str, object]]:
    extras = values.get("fields")
    rows = []
    for index, field in enumerate(extras if isinstance(extras, list) else []):
        kind = str(field.get("kind", ""))
        options = field.get("options") or []
        rows.append(
            {
                "index": index,
                "label": field.get("label", ""),
                "kind": kind,
                "kind_label": _KIND_NAMES.get(kind, kind),
                "required": field.get("required", False),
                "options": "\n".join(str(option) for option in options),
                "option_count": len(options),
            }
        )
    return rows


def _form_preview(
    workspace_id: int, integration: "Integration", values: dict[str, object]
) -> dict[str, object]:
    """The page and the task an example request makes, from the form as
    typed; an error instead when the form cannot be shown."""
    try:
        shown = parse_form(values)
        task = preview_integration.execute(
            workspace_id,
            integration.pk,
            json.dumps(sample_answers(shown)),
            form=parse_form_edit(values),
        )
    except IntegrationError as exc:
        return {"preview_error": str(exc)}
    return {"shown_form": shown, "preview": task}


def _typed_form_config(request: HttpRequest) -> tuple[FormConfigForm, dict[str, object]]:
    form = FormConfigForm(request.POST)
    form.is_valid()  # The column and the buttons; the domain checks the form.
    return form, typed_form(request.POST)


@require_POST
def form_config_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """Save the Form tab. Add field and Remove save it too, with that
    change, so what was typed is never lost."""
    integration = _form_or_404(request, integration_id)
    form, values = _typed_form_config(request)
    added, removed = form.added(), form.cleaned_data.get("remove")
    if added:
        values = with_new_field(values, added)
    elif removed is not None:
        values = without_field(values, removed)
    column_id = form.cleaned_data.get("column_id")
    try:
        edit = parse_integration_edit(column_id=column_id, form=values)
        update_integration.execute(
            integration.board.workspace_id, integration_id, edit, actor=current_actor(request)
        )
    except PAGE_ERRORS as exc:
        context: dict[str, object] = {
            "form_values": values,
            "typed_column_id": column_id,
            "form_error": str(exc),
        }
        return _detail_page(request, integration, "form", context, 422)
    done = "Field added." if added else "Field removed." if removed is not None else "Form saved."
    messages.success(request, done)
    return redirect(_detail_url(integration, "form"))


@require_POST
def form_preview_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """The live preview (htmx, on every edit of the Form tab), or the whole
    tab with it for the Preview button without JS. Changes nothing."""
    integration = _form_or_404(request, integration_id)
    form, values = _typed_form_config(request)
    if request.headers.get("HX-Request"):
        context = {
            "integration": integration,
            **_form_preview(integration.board.workspace_id, integration, values),
        }
        return render(request, "integrations/_form_preview.html", context)
    typed = {"form_values": values, "typed_column_id": form.cleaned_data.get("column_id")}
    return _detail_page(request, integration, "form", typed)


def _share_context(request: HttpRequest, integration: "Integration") -> dict[str, object]:
    form = parse_form(integration.form)
    link = request.build_absolute_uri(
        reverse("integrations:public_form", args=[integration.public_id])
    )
    return {
        "form_link": link,
        "embed_code": (
            f'<iframe src="{link}?embed=1"\n  title="{escape(form.title)}"\n'
            '  style="width:100%;height:720px;border:0"></iframe>'
        ),
        "origins_text": "\n".join(form.embed_origins),
        "sender_limit": SENDER_LIMIT.limit,
        "sender_minutes": int(SENDER_LIMIT.window.total_seconds() // 60),
        "form_limit": FORM_LIMIT.limit,
    }


@require_POST
def embed_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """Save the sites allowed to show the form in an iframe (Share tab)."""
    integration = _form_or_404(request, integration_id)
    try:
        edit = parse_integration_edit(form={"embed_origins": embed_origins(request.POST)})
        update_integration.execute(
            integration.board.workspace_id, integration_id, edit, actor=current_actor(request)
        )
    except PAGE_ERRORS as exc:
        context: dict[str, object] = {
            "origins_text": request.POST.get("embed_origins", ""),
            "embed_error": str(exc),
        }
        return _detail_page(request, integration, "share", context, 422)
    messages.success(request, "Sites saved.")
    return redirect(_detail_url(integration, "share"))


# ---------------------------------------------------------------------------
# An email integration's tabs (K136.3, K140 prototype screen 4): Address
# (UI-only, issue_email_address), Senders and Rules (update_integration,
# the MCP tool's use case) and Deliveries, with "Allow sender" on an email
# turned away for its sender. Every tab says when this server receives no
# email; none says anything about Resend's quota (approval #55).


def _email_or_404(request: HttpRequest, integration_id: int) -> "Integration":
    integration = _integration_or_404(request, integration_id)
    if integration.preset != Preset.EMAIL:
        raise Http404("Not an email integration.")
    return integration


def _email_tab_context(
    request: HttpRequest, workspace_id: int, integration: "Integration", tab: str
) -> dict[str, object]:
    settings = parse_email(integration.email)
    context: dict[str, object] = {
        "email_settings": settings,
        "receiving_off": not email_receiving_on.execute(),
    }
    if tab == "address":
        context["email_address"] = _address_of(integration)
        context["confirm_change"] = request.GET.get("confirm") == "change"
    elif tab == "senders":
        context["who"] = "any" if settings.accept_any else "list"
        context["senders_text"] = "\n".join(settings.allowed_senders)
    elif tab == "rules":
        context["columns"] = list_columns.execute(workspace_id, integration.board_id)
        context["max_attachments"] = MAX_ATTACHMENTS
        context["max_attachment_bytes"] = MCP_MAX_BYTES
    else:
        deliveries = list_integration_deliveries.execute(workspace_id, integration.pk)
        context["is_email"] = True
        context["rows"] = [_email_row(delivery, settings) for delivery in deliveries]
    return context


def _email_row(delivery: "IntegrationDelivery", settings: EmailSettings) -> dict[str, object]:
    """A delivery with what its log kept of the email: the sender and the
    subject (until it is applied), and whether to offer "Allow sender"."""
    sender = str(delivery.extracted.get("sender", ""))
    return {
        "delivery": delivery,
        "sender": sender,
        "subject": delivery.extracted.get("title", ""),
        "allow": offers_allow_sender(delivery.reason, sender, settings),
    }


@require_POST
def email_senders_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """Save who can send: the listed senders, or anyone with the address."""
    integration = _email_or_404(request, integration_id)
    form = EmailSendersForm(request.POST)
    typed: dict[str, object] = {
        "who": request.POST.get("who", ""),
        "senders_text": request.POST.get("allowed_senders", ""),
    }
    if not form.is_valid():
        context = {**typed, "senders_error": "Choose who can send."}
        return _detail_page(request, integration, "senders", context, 422)
    try:
        edit = parse_integration_edit(email=form.edit())
        update_integration.execute(
            integration.board.workspace_id, integration_id, edit, actor=current_actor(request)
        )
    except PAGE_ERRORS as exc:
        context = {**typed, "senders_error": str(exc)}
        return _detail_page(request, integration, "senders", context, 422)
    messages.success(request, "Senders saved.")
    return redirect(_detail_url(integration, "senders"))


@require_POST
def allow_sender_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """Deliveries' "Allow sender": the sender of one of this integration's
    emails turned away for its sender joins the list (allow_sender merges
    it under the integration's lock). Its next email becomes a task."""
    integration = _email_or_404(request, integration_id)
    form = AllowSenderForm(request.POST)
    if not form.is_valid():
        context: dict[str, object] = {"deliveries_error": str(NoSenderToAllow())}
        return _detail_page(request, integration, "deliveries", context, 422)
    try:
        sender = allow_sender.execute(
            integration.board.workspace_id,
            integration_id,
            form.cleaned_data["delivery_id"],
            actor=current_actor(request),
        )
    except PAGE_ERRORS as exc:
        context = {"deliveries_error": str(exc)}
        return _detail_page(request, integration, "deliveries", context, 422)
    messages.success(request, f"{sender} can now send to this address.")
    return redirect(_detail_url(integration, "deliveries"))


@require_POST
def email_rules_view(request: HttpRequest, integration_id: int) -> HttpResponse:
    """Save where new tasks go, what a reply does and whether attachments
    are kept."""
    integration = _email_or_404(request, integration_id)
    form = EmailRulesForm(request.POST)
    if not form.is_valid():
        context: dict[str, object] = {"rules_error": "Choose where tasks go and what replies do."}
        return _detail_page(request, integration, "rules", context, 422)
    data = form.cleaned_data
    try:
        edit = parse_integration_edit(
            column_id=data["column_id"],
            on_grouped_done=data["on_grouped_done"],
            email={"replies": data["replies"], "keep_attachments": data["keep_attachments"]},
        )
        update_integration.execute(
            integration.board.workspace_id, integration_id, edit, actor=current_actor(request)
        )
    except PAGE_ERRORS as exc:
        return _detail_page(request, integration, "rules", {"rules_error": str(exc)}, 422)
    messages.success(request, "Rules saved.")
    return redirect(_detail_url(integration, "rules"))
