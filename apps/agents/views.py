from typing import TYPE_CHECKING
from uuid import UUID

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import redirect_to_login
from django.http import (
    FileResponse,
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
)
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.agents.domain.connect_apps import CONNECT_APPS
from apps.agents.domain.credentials import NewWorkspaceToken
from apps.agents.domain.entities import AgentCard, AgentData
from apps.agents.domain.exceptions import (
    AgentError,
    AgentNotFound,
    AvatarNotFound,
    AvatarsNotConfigured,
    ImageError,
    InvalidToken,
    InvalidTokenLabel,
    InvalidWebhookAuthorization,
    WorkspaceTokenNotFound,
)
from apps.agents.domain.tokens import mask_token
from apps.agents.forms import (
    PALETTE_CHOICES,
    AgentEditForm,
    AgentImageForm,
    WebhookForm,
    WorkspaceTokenForm,
    WorkspaceWebhookForm,
)
from apps.agents.usecases import (
    archive_agent,
    avatars_enabled,
    check_reach,
    create_agent,
    get_agent,
    issue_workspace_token,
    list_agent_cards,
    list_workspace_tokens,
    open_avatar,
    open_avatar_with_token,
    revoke_agent_token,
    revoke_workspace_token,
    rotate_webhook_secret,
    rotate_workspace_token,
    set_agent_webhook,
    unarchive_agent,
    update_agent,
)
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import get_board, list_boards
from apps.dispatches.domain.exceptions import (
    InvalidManagerAgent,
    NoWebhookUrl,
    NoWorkspaceWebhook,
)
from apps.dispatches.usecases import (
    get_workspace_webhook,
    rotate_workspace_webhook_secret,
    send_test_dispatch,
    send_workspace_webhook_test,
    set_workspace_webhook,
    set_workspace_webhook_enabled,
)
from apps.oauth.domain.clients import redirect_host
from apps.oauth.domain.discovery import connect_address
from apps.oauth.usecases import list_oauth_connections
from apps.playbooks.usecases import list_role_excerpts
from core.bearer import bearer_token
from core.ids import parse_positive_id
from core.last_board import last_board_id
from core.reach import check_form_ids
from core.workspace import current_actor, current_workspace_id, reachable_board_ids

if TYPE_CHECKING:
    from apps.agents.models import WorkspaceToken
    from apps.boards.models import Board

# Pages that show a raw token are never_cache (no-store), and the token is
# never put in the session: leaving the page loses it for good.
# The webhook signing secret follows the same rules. Webhook settings (URL,
# secret rotation, test dispatch) are UI-only too (ADR-001, Exceptions), and
# so are workspace MCP tokens (K31.1) and the workspace webhook (K31.6).


# `context` may hold a signing secret just minted and already committed: an
# error report of a failure while rendering must mask it (they only mask with
# DEBUG off; with DEBUG on the page must not crash at all).
@sensitive_variables("context")
def _agent_page(
    request: HttpRequest,
    agent_id: int,
    context: dict[str, object] | None = None,
    status: int = 200,
    *,
    board_id: int | None = None,
) -> HttpResponse:
    """An agent's page in its board's settings (K409.2, in place of K121.4's
    modal): Profile (image, name, color), Role, Connection and Archive.
    An error comes back here with what was typed (422). `board_id`, from
    the URL, must be the agent's board: another one is 404."""
    workspace_id = current_workspace_id(request)
    card = _card(workspace_id, agent_id)
    if board_id is not None and card.board_id != board_id:
        raise Http404("No such agent on this board.")
    full = {
        "board": _board(workspace_id, card.board_id),
        "section": "agents",
        "subpage": True,
        "agent": card,
        "role": list_role_excerpts.execute(workspace_id).get(agent_id),
        "palette": PALETTE_CHOICES,
        "avatars_enabled": avatars_enabled.execute(),
        "workspace_webhook": get_workspace_webhook.execute(workspace_id),
        **(context or {}),
    }
    return render(request, "agents/agent.html", full, status=status)


def _card(workspace_id: int, agent_id: int) -> AgentCard:
    for card in list_agent_cards.execute(workspace_id):
        if card.id == agent_id:
            return card
    raise Http404(str(AgentNotFound()))


def _board(workspace_id: int, board_id: int) -> "Board":
    try:
        return get_board.execute(workspace_id, board_id)
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc


def _board_agents_page(
    request: HttpRequest, board_id: int, context: dict[str, object] | None = None, status: int = 200
) -> HttpResponse:
    """A board's Agents in its settings (K409.2): its active agents, each a
    link to its page, its archived ones apart with Restore, and New agent
    (open again with an error, 422, and what was typed)."""
    workspace_id = current_workspace_id(request)
    cards = [c for c in list_agent_cards.execute(workspace_id) if c.board_id == board_id]
    roles = list_role_excerpts.execute(workspace_id)
    full = {
        "board": _board(workspace_id, board_id),
        "section": "agents",
        "agents": [(c, roles.get(c.id)) for c in cards if not c.archived_at],
        "archived_agents": [c for c in cards if c.archived_at],
        "form_data": {"name": "", "color": PALETTE_CHOICES[0][0]},
        "palette": PALETTE_CHOICES,
        "workspace_webhook": get_workspace_webhook.execute(workspace_id),
        "ai_connected": bool(
            list_workspace_tokens.execute(workspace_id)
            or list_oauth_connections.execute(workspace_id)
        ),
        **(context or {}),
    }
    return render(request, "agents/board_agents.html", full, status=status)


@sensitive_variables("context")
def _connect_page(
    request: HttpRequest, context: dict[str, object] | None = None, status: int = 200
) -> HttpResponse:
    """Connect AI (K121.1; the workspace's own page since K409.3): how MCP clients reach
    the workspace, OAuth connections and workspace tokens."""
    context = dict(context or {})
    workspace_id = current_workspace_id(request)
    context["workspace_tokens"] = list_workspace_tokens.execute(workspace_id)
    context["oauth_connections"] = [
        (connection, _first_redirect_host(connection))
        for connection in list_oauth_connections.execute(workspace_id)
    ]
    context["oauth_mcp_url"] = connect_address(settings.PUBLIC_BASE_URL)
    # The steps of the "Connect an AI app" assistant (K121.3).
    context["connect_apps"] = CONNECT_APPS
    return render(request, "agents/connect.html", context, status=status)


def _agent_url(agent_id: int) -> str:
    """The agent's page, where every action on the agent comes back to."""
    agent = get_agent.execute(agent_id)
    return reverse("agents:agent", args=[agent.board_id, agent_id])


def _old_agents_target(request: HttpRequest) -> str:
    """Where the old Agents page (/agents/, K121.4) now is (K409.2): the
    agent of ?edit=<id>, the board of ?board=<id>, else the board last
    opened in this browser, or the first one the person opens. An id out
    of reach is ignored, like an unknown one."""
    workspace_id = current_workspace_id(request)
    reachable = [
        b.id for b in list_boards.execute(workspace_id, within=reachable_board_ids(request))
    ]
    edit = parse_positive_id(request.GET.get("edit", ""))
    for card in list_agent_cards.execute(workspace_id):
        if card.id == edit and card.board_id in reachable:
            return reverse("agents:agent", args=[card.board_id, card.id])
    for wanted in (parse_positive_id(request.GET.get("board", "")), last_board_id(request)):
        if wanted in reachable:
            return reverse("agents:board_agents", args=[wanted])
    if reachable:
        return reverse("agents:board_agents", args=[reachable[0]])
    return reverse("core:my_boards")


@sensitive_variables("raw_token")
def _connection(request: HttpRequest, raw_token: str) -> dict[str, str]:
    """The MCP URL and header a client needs, and the key alone (Connect AI
    shows the key; the header is in its "Technical details", K121.2). /mcp is
    Bearer-only (docs/mcp.md): the token goes in the Authorization header,
    never in the URL, where it would reach logs."""
    return {
        "endpoint": request.build_absolute_uri(reverse("mcp:endpoint")),
        "key": raw_token,
        "masked_key": mask_token(raw_token),
        "header_value": f"Bearer {raw_token}",
        "masked_header_value": f"Bearer {mask_token(raw_token)}",
    }


def _new_workspace_token(request: HttpRequest, token: NewWorkspaceToken) -> dict[str, object]:
    """Context for the one-time panel of a workspace token just issued or
    rotated, shown in that token's row."""
    return {
        "new_workspace_token": _connection(request, token.raw),
        "new_workspace_token_id": token.id,
    }


@never_cache
@require_http_methods(["GET"])
def connect_view(request: HttpRequest) -> HttpResponse:
    return _connect_page(request)


@require_http_methods(["GET"])
def old_connect_view(request: HttpRequest) -> HttpResponse:
    """Connect AI's address under "AI & agents", before K409.3."""
    return redirect("agents:connect", permanent=True)


@require_http_methods(["GET"])
def agents_view(request: HttpRequest) -> HttpResponse:
    """The old Agents page (K121.4): agents live in their
    board's settings since K409.2. A 302, not a 301 (K425): the target
    depends on who is signed in and the board last opened, and a browser
    keeps a 301."""
    return redirect(_old_agents_target(request))


@never_cache
@require_http_methods(["GET", "POST"])
def board_agents_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """A board's Agents (K409.2); a POST is its New agent, through the use
    case of the MCP create_agent tool, and goes on to the agent's page."""
    if request.method == "GET":
        return _board_agents_page(request, board_id)
    form = AgentEditForm(request.POST)
    form.is_valid()  # Always valid: the rules are create_agent's.
    data = AgentData(name=form.cleaned_data["name"], color=form.cleaned_data["color"])
    try:
        agent = create_agent.execute(
            current_workspace_id(request), data, actor=current_actor(request), board_id=board_id
        )
    except AgentError as exc:
        context: dict[str, object] = {"error": str(exc), "form_data": form.cleaned_data}
        return _board_agents_page(request, board_id, context, status=422)
    # K64 (approval #31): MCP connects through workspace tokens, so a new
    # agent gets no agent token.
    messages.success(request, f"{agent.name} created.")
    return redirect("agents:agent", board_id=board_id, agent_id=agent.id)


@never_cache
@require_http_methods(["GET"])
def agent_view(request: HttpRequest, board_id: int, agent_id: int) -> HttpResponse:
    return _agent_page(request, agent_id, board_id=board_id)


@require_POST
def edit_agent_view(request: HttpRequest, agent_id: int) -> HttpResponse:
    """Save the image, name and color of the agent's Profile (K121.4,
    K219.2, K409.2), through the use case of the MCP `update_agent` tool.
    An error re-renders the agent's page with the input kept (422): an
    image's on the Image field, any other on the name field."""
    form = AgentEditForm(request.POST)
    form.is_valid()  # Always valid: the rules are update_agent's.
    name, color = form.cleaned_data["name"], form.cleaned_data["color"]
    image_form = AgentImageForm(request.POST, request.FILES)
    if not image_form.is_valid():
        return _edit_error(
            request, agent_id, name, color, image_error=str(image_form.errors["image"][0])
        )
    try:
        result = update_agent.execute(
            current_workspace_id(request),
            agent_id,
            name=name,
            color=color,
            image=image_form.image_bytes(),
            actor=current_actor(request),
        )
    except AgentNotFound as exc:
        raise Http404(str(exc)) from exc
    except (ImageError, AvatarsNotConfigured) as exc:
        return _edit_error(request, agent_id, name, color, image_error=str(exc))
    except AgentError as exc:
        return _edit_error(request, agent_id, name, color, error=str(exc))
    messages.success(request, f"{result.agent.name} saved.")
    return redirect(_agent_url(agent_id))


def _edit_error(
    request: HttpRequest,
    agent_id: int,
    name: str,
    color: str,
    *,
    error: str = "",
    image_error: str = "",
) -> HttpResponse:
    context: dict[str, object] = {
        "edit_error": error,
        "edit_image_error": image_error,
        "edit_form_data": {"name": name, "color": color},
    }
    return _agent_page(request, agent_id, context, status=422)


def _released(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


@require_POST
def archive_agent_view(request: HttpRequest, agent_id: int) -> HttpResponse:
    """Archive after the agent page's confirmation (K109.3, K409.2), through
    the use case of the MCP `archive_agent` tool. The flash says what it
    released; the board's Agents lists it under Archived."""
    try:
        result = archive_agent.execute(
            current_workspace_id(request), agent_id, actor=current_actor(request)
        )
    except AgentNotFound as exc:
        raise Http404(str(exc)) from exc
    except AgentError as exc:
        messages.error(request, str(exc))
        return redirect(_agent_url(agent_id))
    tasks = _released(len(result.unassigned_task_ids), "open task", "open tasks")
    requests = _released(len(result.withdrawn_request_ids), "approval request", "approval requests")
    messages.success(
        request, f"{result.agent.name} archived: unassigned from {tasks}, {requests} withdrawn."
    )
    return redirect("agents:board_agents", board_id=result.agent.board_id)


@require_POST
def restore_agent_view(request: HttpRequest, agent_id: int) -> HttpResponse:
    """Restore from a board's archived agents (K109.3, K409.2), through the
    use case of the MCP `unarchive_agent` tool; on to the agent's page."""
    try:
        result = unarchive_agent.execute(
            current_workspace_id(request), agent_id, actor=current_actor(request)
        )
    except AgentNotFound as exc:
        raise Http404(str(exc)) from exc
    messages.success(request, f"{result.agent.name} restored.")
    return redirect(_agent_url(agent_id))


@require_POST
def revoke_token_view(request: HttpRequest, agent_id: int) -> HttpResponse:
    try:
        revoke_agent_token.execute(current_workspace_id(request), agent_id)
    except AgentNotFound as exc:
        raise Http404(str(exc)) from exc
    return redirect(_agent_url(agent_id))


@sensitive_variables("issued")
@never_cache
@require_POST
def issue_workspace_token_view(request: HttpRequest) -> HttpResponse:
    form = WorkspaceTokenForm(request.POST)
    # The label is never typed back on an error: the field renders empty.
    if not form.is_valid():
        return _connect_page(
            request, {"workspace_token_error": form.errors["label"][0]}, status=422
        )
    try:
        issued = issue_workspace_token.execute(
            current_workspace_id(request), form.cleaned_data["label"], current_actor(request)
        )
    except InvalidTokenLabel as exc:
        return _connect_page(request, {"workspace_token_error": str(exc)}, status=422)
    return _connect_page(request, _new_workspace_token(request, issued), status=201)


@sensitive_variables("rotated")
@never_cache
@require_POST
def rotate_workspace_token_view(request: HttpRequest, token_id: int) -> HttpResponse:
    try:
        rotated = rotate_workspace_token.execute(
            current_workspace_id(request), token_id, current_actor(request)
        )
    except WorkspaceTokenNotFound:
        # Usually a double-submitted Replace: the first one already replaced
        # it. Said in Connect AI's words (K121.2), not the exception's.
        messages.error(request, "This access key no longer exists; it may have been deleted.")
        return redirect("agents:connect")
    return _connect_page(request, _new_workspace_token(request, rotated))


@require_POST
def revoke_workspace_token_view(request: HttpRequest, token_id: int) -> HttpResponse:
    try:
        revoke_workspace_token.execute(
            current_workspace_id(request), token_id, current_actor(request)
        )
    except WorkspaceTokenNotFound as exc:
        raise Http404(str(exc)) from exc
    messages.success(request, "Access key deleted.")
    return redirect("agents:connect")


@require_POST
def revoke_oauth_connection_view(request: HttpRequest, token_id: int) -> HttpResponse:
    # The same use case as a workspace token: a connection is one (K107 D1).
    try:
        revoke_workspace_token.execute(
            current_workspace_id(request), token_id, current_actor(request)
        )
    except WorkspaceTokenNotFound as exc:
        raise Http404(str(exc)) from exc
    messages.success(request, "App disconnected.")
    return redirect("agents:connect")


def _first_redirect_host(connection: "WorkspaceToken") -> str:
    """Where the client sends people back: what the list shows to tell two
    clients with the same name apart."""
    client = connection.oauth_application
    uris = client.redirect_uris.split() if client is not None else []
    return redirect_host(uris[0]) if uris else ""


def _new_secret(agent_id: int, secret: str) -> dict[str, object]:
    """Context for the one-time "Copy this signing secret now" panel."""
    return {"new_secret": secret, "new_secret_agent_id": agent_id}


# The Authorization value is a credential: masked in error reports (they
# only mask with DEBUG off; with DEBUG on the page must not crash at all).
@sensitive_post_parameters("webhook_authorization")
@sensitive_variables("authorization", "form")
@never_cache
@require_POST
def webhook_view(request: HttpRequest, agent_id: int) -> HttpResponse:
    form = WebhookForm(request.POST)
    if not form.is_valid():
        return _invalid_webhook_form(request, agent_id, form)
    url = form.cleaned_data["webhook_url"]
    authorization = form.cleaned_data["webhook_authorization"]
    workspace_id = current_workspace_id(request)
    try:
        # Read before saving, to tell whether a blank field removed a value.
        # set_agent_webhook checks the workspace: another one's agent is 404.
        agent = get_agent.execute(agent_id)
        had_authorization = bool(agent.webhook_authorization)
        secret = set_agent_webhook.execute(
            workspace_id, agent_id, url, authorization, actor=current_actor(request)
        )
    except AgentNotFound as exc:
        raise Http404(str(exc)) from exc
    except InvalidWebhookAuthorization as exc:
        context = {"authorization_error": str(exc), "webhook_error_agent_id": agent_id}
        return _agent_page(request, agent_id, {**context, "typed_url": url}, status=422)
    except AgentError as exc:
        context = {"webhook_error": str(exc), "webhook_error_agent_id": agent_id, "typed_url": url}
        return _agent_page(request, agent_id, context, status=422)
    name = agent.name
    for message in _authorization_messages(name, url, authorization, had_authorization):
        messages.success(request, message)
    if secret is not None:
        return _agent_page(request, agent_id, _new_secret(agent_id, secret))
    messages.success(request, _webhook_saved_message(name, url, had_authorization))
    return redirect(_agent_url(agent_id))


def _invalid_webhook_form(request: HttpRequest, agent_id: int, form: WebhookForm) -> HttpResponse:
    # Only Django's own checks fail here (a NUL character); the business
    # rules are set_agent_webhook's. Only a URL that passed is typed back
    # (cleaned_data holds valid fields only); the Authorization never is.
    typed_url = form.cleaned_data.get("webhook_url", "")
    context: dict[str, object] = {"webhook_error_agent_id": agent_id, "typed_url": typed_url}
    if "webhook_authorization" in form.errors:
        context["authorization_error"] = form.errors["webhook_authorization"][0]
    else:
        context["webhook_error"] = form.errors["webhook_url"][0]
    return _agent_page(request, agent_id, context, status=422)


def _authorization_messages(
    name: str, url: str, authorization: str | None, had_authorization: bool
) -> list[str]:
    # Removing the URL removes the Authorization too; that message says so.
    if authorization is None or not url.strip():
        return []
    if authorization.strip():
        return [f"Authorization saved for {name}."]
    return [f"Authorization removed for {name}."] if had_authorization else []


def _webhook_saved_message(name: str, url: str, had_authorization: bool) -> str:
    # The secret panel already confirms a first URL; a later change has no
    # visible effect but the field's value, so say it worked and that the
    # agent keeps verifying with the same secret.
    if not url.strip():
        suffix = ", with its Authorization" if had_authorization else ""
        return f"Webhook of {name} removed{suffix}."
    return f"Webhook URL of {name} saved. Its signing secret is unchanged."


@never_cache
@require_POST
def rotate_webhook_secret_view(request: HttpRequest, agent_id: int) -> HttpResponse:
    try:
        secret = rotate_webhook_secret.execute(
            current_workspace_id(request), agent_id, actor=current_actor(request)
        )
    except AgentNotFound as exc:
        raise Http404(str(exc)) from exc
    return _agent_page(request, agent_id, _new_secret(agent_id, secret))


@require_POST
def send_test_view(request: HttpRequest, agent_id: int) -> HttpResponse:
    try:
        send_test_dispatch.execute(current_workspace_id(request), agent_id)
    except AgentNotFound as exc:
        raise Http404(str(exc)) from exc
    except NoWebhookUrl as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Test webhook queued.")
    return redirect(_agent_url(agent_id))


# The workspace webhook (K31.6): one per workspace, managed by people on this
# page only (ADR-001, Exceptions). Same contract as an agent's webhook: the
# signing secret shows once, the Authorization value is write-only (never
# typed back, a blank save removes it, a post without it keeps it).


# In the order their errors are shown when several fields fail at once.
_WS_WEBHOOK_FIELDS = ("webhook_authorization", "webhook_url", "manager_agent_id")


def _ws_webhook_error(field: str, message: str, url: str, manager: int | None) -> dict[str, object]:
    """Context for an error in the workspace webhook form. Only a URL and a
    manager that passed the form are typed back; the Authorization never."""
    return {
        "ws_webhook_error_field": field,
        "ws_webhook_error": message,
        "ws_webhook_typed_url": url,
        "ws_webhook_typed_manager": manager,
    }


def _invalid_ws_webhook_form(request: HttpRequest, form: WorkspaceWebhookForm) -> HttpResponse:
    # Only Django's own checks fail here (a NUL character, a manager that is
    # not a number), and only on these fields. Each message quotes nothing
    # posted; a bad manager gets the use case's own message.
    field = next(f for f in _WS_WEBHOOK_FIELDS if f in form.errors)
    message = str(form.errors[field][0])
    if field == "manager_agent_id":
        message = str(InvalidManagerAgent())
    url = form.cleaned_data.get("webhook_url", "")
    manager = form.cleaned_data.get("manager_agent_id")
    return _connect_page(request, _ws_webhook_error(field, message, url, manager), status=422)


def _ws_authorization_message(authorization: str | None, had_authorization: bool) -> list[str]:
    if authorization is None:
        return []
    if authorization.strip():
        return ["Workspace webhook Authorization saved."]
    return ["Workspace webhook Authorization removed."] if had_authorization else []


@sensitive_post_parameters("webhook_authorization")
@sensitive_variables("authorization", "form", "secret")
@never_cache
@require_POST
def workspace_webhook_view(request: HttpRequest) -> HttpResponse:
    form = WorkspaceWebhookForm(request.POST)
    if not form.is_valid():
        return _invalid_ws_webhook_form(request, form)
    url = form.cleaned_data["webhook_url"]
    authorization = form.cleaned_data["webhook_authorization"]
    manager = form.cleaned_data["manager_agent_id"]
    workspace_id = current_workspace_id(request)
    before = get_workspace_webhook.execute(workspace_id)
    try:
        check_form_ids(request, check_reach.agent, manager, lambda _: InvalidManagerAgent())
        secret = set_workspace_webhook.execute(
            workspace_id, manager, url, authorization, actor=current_actor(request)
        )
    except InvalidManagerAgent as exc:
        return _connect_page(
            request, _ws_webhook_error("manager_agent_id", str(exc), url, None), 422
        )
    except InvalidWebhookAuthorization as exc:
        context = _ws_webhook_error("webhook_authorization", str(exc), url, manager)
        return _connect_page(request, context, status=422)
    except AgentError as exc:
        return _connect_page(request, _ws_webhook_error("webhook_url", str(exc), url, manager), 422)
    had_authorization = before is not None and before.has_authorization
    for message in _ws_authorization_message(authorization, had_authorization):
        messages.success(request, message)
    if secret is not None:
        return _connect_page(request, {"new_ws_webhook_secret": secret}, status=201)
    messages.success(request, "Workspace webhook saved. Its signing secret is unchanged.")
    return redirect("agents:connect")


def _set_ws_webhook_enabled(request: HttpRequest, enabled: bool) -> HttpResponse:
    try:
        set_workspace_webhook_enabled.execute(
            current_workspace_id(request), enabled, actor=current_actor(request)
        )
    except NoWorkspaceWebhook as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            "Workspace webhook on: wake-ups now go to the manager agent."
            if enabled
            else "Workspace webhook off: each agent's own webhook gets its dispatches again.",
        )
    return redirect("agents:connect")


@require_POST
def enable_workspace_webhook_view(request: HttpRequest) -> HttpResponse:
    return _set_ws_webhook_enabled(request, True)


@require_POST
def disable_workspace_webhook_view(request: HttpRequest) -> HttpResponse:
    return _set_ws_webhook_enabled(request, False)


@sensitive_variables("secret")
@never_cache
@require_POST
def rotate_workspace_webhook_secret_view(request: HttpRequest) -> HttpResponse:
    try:
        secret = rotate_workspace_webhook_secret.execute(
            current_workspace_id(request), actor=current_actor(request)
        )
    except NoWorkspaceWebhook as exc:
        messages.error(request, str(exc))
        return redirect("agents:connect")
    return _connect_page(request, {"new_ws_webhook_secret": secret})


@require_POST
def send_workspace_webhook_test_view(request: HttpRequest) -> HttpResponse:
    try:
        send_workspace_webhook_test.execute(
            current_workspace_id(request), actor=current_actor(request)
        )
    except NoWorkspaceWebhook as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request, "Test queued for the workspace webhook. Its health shows the result."
        )
    return redirect("agents:connect")


# Each upload gets a new image id, so the bytes at a URL never change.
AVATAR_CACHE_CONTROL = "private, max-age=31536000, immutable"


@login_not_required
@require_safe
def avatar_view(request: HttpRequest, image_id: UUID) -> HttpResponseBase:
    """`GET /avatars/<id>.webp`: a profile image (K219), for a person
    signed in to its workspace or an agent with an MCP token of it
    (`Authorization: Bearer`), as the attachment download (K85.2).

    Public to the login middleware because an agent has no session; a
    request with neither goes to the login page. Anything else (another
    workspace, unknown, a bad token, no storage on this server) is the same
    404: an image is never essential, the initials stand in for it.
    """
    token = bearer_token(request)
    if token is None and not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    try:
        if token is None:
            file = open_avatar.execute(current_workspace_id(request), image_id)
        else:
            file = open_avatar_with_token.execute(token, image_id)
    except (InvalidToken, AvatarNotFound, AvatarsNotConfigured) as exc:
        raise Http404 from exc
    response = FileResponse(file, content_type="image/webp")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = AVATAR_CACHE_CONTROL
    return response
