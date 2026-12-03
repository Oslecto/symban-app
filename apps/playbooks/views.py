"""A board's playbook pages (K44.2; per board since K57.2, in the board's
settings since K409.3) and an agent's role pages (K44.4, under the agent
since K409.2): read,
edit with a server-side preview, history, one version's changes and
restore. Thin adapters over the same use cases as the MCP tools (ADR-001).

Both kinds of page run the same flow through the helpers below, given a
DocumentPage (what the templates say and link to) and the use cases bound
to their subject."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
from urllib.parse import urlsplit

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.usecases import get_agent
from apps.boards.domain.exceptions import BoardNotFound
from apps.playbooks.domain.entities import (
    KEEP_RUNNING_MAX_LENGTH,
    PLAYBOOK_MAX_LENGTH,
    ROLE_MAX_LENGTH,
    AgentRole,
    Document,
    Revision,
    RevisionChange,
    RevisionSummary,
    SaveResult,
)
from apps.playbooks.domain.exceptions import (
    ContentTooLong,
    PlaybookChanged,
    RevisionNotFound,
)
from apps.playbooks.forms import DocumentForm, HistoryQuery, RestoreForm
from apps.playbooks.usecases import (
    get_agent_role,
    get_agent_role_change,
    get_playbook,
    get_playbook_board,
    get_playbook_change,
    list_agent_role_revisions,
    list_playbook_revisions,
    revert_agent_role,
    revert_playbook,
    update_agent_role,
    update_playbook,
)
from core.ids import parse_positive_id
from core.workspace import current_actor, current_workspace_id, reachable_board_ids

if TYPE_CHECKING:
    from apps.boards.models import Board

# The full history on one page up to here; older ones behind a link.
HISTORY_PAGE_SIZE = 50

# A use case bound to its subject (the workspace's playbook, or one role).
Save = Callable[[str, int, Actor], SaveResult]
Revert = Callable[[int, int, Actor], SaveResult]
History = Callable[[int | None], list[RevisionSummary]]


@dataclass(frozen=True)
class DocumentPage:
    """What the shared templates say and link to. A version's page is
    `history_url` + "<version>/", its restore + "restore/"."""

    title: str
    edit_title: str
    noun: str
    label: str
    max_length: int
    read_url: str
    edit_url: str
    history_url: str
    empty_text: str
    write_label: str
    back_url: str
    back_label: str
    # The board whose settings the page sits in (K409.2, K409.3): the
    # playbook's own (K57.2), or the board of the role's agent; the item
    # of its nav it is under ("playbook", or "agents" for a role); and the
    # steps of the breadcrumb before the page's own, (label, URL) each.
    board: "Board"
    section: str
    crumbs: tuple[tuple[str, str], ...] = ()
    # K438: a "Keep it running" instruction's layer, "board" or "mine"
    # (K438.2); empty for a playbook or a role.
    layer: str = ""


def _playbook_page(board: "Board") -> DocumentPage:
    return DocumentPage(
        title="Playbook",
        edit_title="Edit playbook",
        noun="playbook",
        label="Playbook",
        max_length=PLAYBOOK_MAX_LENGTH,
        read_url=reverse("playbooks:read", args=[board.id]),
        edit_url=reverse("playbooks:edit", args=[board.id]),
        history_url=reverse("playbooks:history", args=[board.id]),
        empty_text=(
            f"No playbook for {board.name} yet. Write the rules every person and agent "
            "of this board follows: the columns, who owns each one, how to ask for approval."
        ),
        write_label="Write playbook",
        back_url=reverse("boards:settings", args=[board.id]),
        back_label=f"Back to {board.name} settings",
        board=board,
        section="playbook",
    )


def _role_page(role: AgentRole, board: "Board") -> DocumentPage:
    ids = [board.id, role.agent_id]
    agent_url = reverse("agents:agent", args=ids)
    return DocumentPage(
        title=f"Role of {role.agent_name}",
        edit_title=f"Edit role of {role.agent_name}",
        noun="role",
        label="Role",
        max_length=ROLE_MAX_LENGTH,
        read_url=reverse("playbooks:role", args=ids),
        edit_url=reverse("playbooks:role_edit", args=ids),
        history_url=reverse("playbooks:role_history", args=ids),
        empty_text=(
            f"No role for {role.agent_name} yet. Describe what this agent does and what "
            "it must not do."
        ),
        write_label="Write role",
        back_url=agent_url,
        back_label=f"Back to {role.agent_name}",
        board=board,
        section="agents",
        crumbs=(
            ("Agents", reverse("agents:board_agents", args=[board.id])),
            (role.agent_name, agent_url),
        ),
    )


def _keep_running_page(board: "Board", mine: bool) -> DocumentPage:
    """The board's instruction, or (`mine`, K438.2) the signed-in person's
    own, under it."""
    board_url = reverse("playbooks:keep_running", args=[board.id])
    if not mine:
        return DocumentPage(
            title="Keep it running",
            edit_title="Edit Keep it running instruction",
            noun="instruction",
            label="Keep it running",
            max_length=KEEP_RUNNING_MAX_LENGTH,
            read_url=board_url,
            edit_url=reverse("playbooks:keep_running_edit", args=[board.id]),
            history_url=reverse("playbooks:keep_running_history", args=[board.id]),
            empty_text=(
                f"No instruction for {board.name} yet: your AI gets the default message. "
                "Add what this board does differently, for example: restart the "
                "Coordinator's session every day."
            ),
            write_label="Add instruction",
            back_url=reverse("boards:settings", args=[board.id]),
            back_label=f"Back to {board.name} settings",
            board=board,
            section="keep_running",
            layer="board",
        )
    return DocumentPage(
        title="Your Keep it running instruction",
        edit_title="Edit your Keep it running instruction",
        noun="instruction",
        label="Your instruction",
        max_length=KEEP_RUNNING_MAX_LENGTH,
        read_url=reverse("playbooks:my_keep_running", args=[board.id]),
        edit_url=reverse("playbooks:my_keep_running_edit", args=[board.id]),
        history_url=reverse("playbooks:my_keep_running_history", args=[board.id]),
        empty_text=(
            f"You have no instruction of your own for {board.name} yet. Add how you run "
            "your AI, for example: I use Claude Desktop on a Mac."
        ),
        write_label="Add your instruction",
        back_url=board_url,
        back_label="Back to Keep it running",
        board=board,
        section="keep_running",
        crumbs=(("Keep it running", board_url),),
        layer="mine",
    )


# ---- the shared flow -------------------------------------------------------


def _render(
    request: HttpRequest,
    template: str,
    page: DocumentPage,
    context: dict[str, object],
    status: int = 200,
) -> HttpResponse:
    # A page under the section's own (a role, or the playbook's edit,
    # history and versions) marks the nav item aria-current="true".
    full = {
        "doc": page,
        "board": page.board,
        "section": page.section,
        "subpage": page.section == "agents" or template != "document.html",
        **context,
    }
    return render(request, f"playbooks/{template}", full, status=status)


def _read(
    request: HttpRequest,
    page: DocumentPage,
    revision: Revision | None,
    context: dict[str, object] | None = None,
) -> HttpResponse:
    return _render(request, "document.html", page, {"revision": revision, **(context or {})})


def _edit_page(
    request: HttpRequest, page: DocumentPage, context: dict[str, object], status: int = 200
) -> HttpResponse:
    return _render(request, "edit.html", page, context, status)


def _edit(
    request: HttpRequest,
    page: DocumentPage,
    current: Callable[[], Revision | None],
    save: Save,
) -> HttpResponse:
    if request.method == "GET":
        revision = current()
        content = "" if revision is None else revision.content
        base_version = 0 if revision is None else revision.version
        return _edit_page(request, page, {"content": content, "base_version": base_version})
    form = DocumentForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Invalid form.")
    content, base_version = form.cleaned_data["content"], form.cleaned_data["base_version"]
    typed = {"content": content, "base_version": base_version}
    action = request.POST.get("action")
    # Write and Preview are the editor's two tabs (K126): switching saves nothing.
    if action == "write":
        return _edit_page(request, page, typed)
    if action == "preview":
        return _edit_page(request, page, {**typed, "preview": True})
    try:
        result = save(content, base_version, current_actor(request))
    except ContentTooLong as exc:
        return _edit_page(request, page, {**typed, "too_long": exc}, status=422)
    except PlaybookChanged as exc:
        # The text stays; the base moves to the current version, so saving
        # again (after reading the warning) replaces it on purpose.
        context = {**typed, "base_version": exc.current_version, "conflict": current()}
        return _edit_page(request, page, context, status=409)
    if result.changed:
        messages.success(request, f"{page.label} saved (version {result.version}).")
    else:
        messages.info(request, "No changes to save.")
    return redirect(page.read_url)


def _history(
    request: HttpRequest, page: DocumentPage, history: History, current: Revision | None
) -> HttpResponse:
    query = HistoryQuery(request.GET)
    before = query.cleaned_data["before"] if query.is_valid() else None
    context: dict[str, object] = {
        "summaries": history(before),
        "current_version": 0 if current is None else current.version,
        "paged": before is not None,
    }
    return _render(request, "history.html", page, context)


def _version(request: HttpRequest, page: DocumentPage, change: RevisionChange) -> HttpResponse:
    full = request.GET.get("view") == "full"
    return _render(request, "version.html", page, {"change": change, "full": full})


def _restore(
    request: HttpRequest, page: DocumentPage, version: int, revert: Revert
) -> HttpResponse:
    form = RestoreForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Invalid form.")
    try:
        result = revert(version, form.cleaned_data["base_version"], current_actor(request))
    except RevisionNotFound as exc:
        raise Http404(str(exc)) from exc
    except PlaybookChanged as exc:
        messages.error(
            request,
            f"The {page.noun} changed since you opened this page (now version "
            f"{exc.current_version}). Nothing was restored.",
        )
        return redirect(f"{page.history_url}{version}/")
    if result.changed:
        messages.success(request, f"Restored version {version} as version {result.version}.")
    else:
        messages.info(request, f"Version {version} is already the current text.")
    return redirect(page.read_url)


# ---- a board's playbook (K44.2, per board since K57.2) ---------------------

# /b/<id>/ at the start of a path: the board a page was opened from.
_BOARD_PATH = re.compile(r"^/b/(\d+)/")


def _board(request: HttpRequest, board_id: int) -> "Board":
    """The board of the URL, in the person's workspace; 404 otherwise."""
    try:
        board = get_playbook_board.execute(
            current_workspace_id(request), board_id, within=reachable_board_ids(request)
        )
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    # With a board_id get_playbook_board finds the board or raises, never None.
    return cast("Board", board)


def _came_from(request: HttpRequest) -> int | None:
    """The board asked for (?board=<id>) or the one the person came from
    (a /b/<id>/... page of this site); None for neither."""
    asked = parse_positive_id(request.GET.get("board", ""))
    if asked is not None:
        return asked
    referer = urlsplit(request.headers.get("Referer", ""))
    if referer.netloc != request.get_host():
        return None
    match = _BOARD_PATH.match(referer.path)
    return int(match.group(1)) if match else None


@require_GET
def playbook_index_view(request: HttpRequest, rest: str = "") -> HttpResponse:
    """/playbook/ and its old sub-pages (before K57.2 the playbook was the
    workspace's): open the same page on the board asked for or come from,
    else on the first board, in its settings (K409.3). A 302, not a 301
    (K425): the board depends on the Referer and on who is signed in, and
    a browser keeps a 301. A workspace without boards has no playbook."""
    workspace_id, within = current_workspace_id(request), reachable_board_ids(request)
    try:
        board = get_playbook_board.execute(workspace_id, _came_from(request), within=within)
    except BoardNotFound:
        board = get_playbook_board.execute(workspace_id, within=within)
    if board is None:
        messages.info(request, "Create a board first: the playbook belongs to a board.")
        return redirect("core:my_boards")
    return redirect(f"{reverse('playbooks:read', args=[board.id])}{rest}")


@require_GET
def old_playbook_view(request: HttpRequest, board_id: int, rest: str = "") -> HttpResponse:
    """A board's playbook pages before K409.3, under /b/<id>/playbook/: they
    moved into the board's settings."""
    return redirect(f"{reverse('playbooks:read', args=[board_id])}{rest}", permanent=True)


@require_GET
def playbook_view(request: HttpRequest, board_id: int) -> HttpResponse:
    board = _board(request, board_id)
    workspace_id = current_workspace_id(request)
    revision = get_playbook.execute(workspace_id, board_id=board.id)
    return _read(request, _playbook_page(board), revision)


@require_http_methods(["GET", "POST"])
def playbook_edit_view(request: HttpRequest, board_id: int) -> HttpResponse:
    board = _board(request, board_id)
    workspace_id = current_workspace_id(request)

    def save(content: str, base_version: int, actor: Actor) -> SaveResult:
        return update_playbook.execute(
            workspace_id, content, base_version=base_version, actor=actor, board_id=board.id
        )

    def current() -> Revision | None:
        return get_playbook.execute(workspace_id, board_id=board.id)

    return _edit(request, _playbook_page(board), current, save)


@require_GET
def playbook_history_view(request: HttpRequest, board_id: int) -> HttpResponse:
    board = _board(request, board_id)
    workspace_id = current_workspace_id(request)

    def history(before: int | None) -> list[RevisionSummary]:
        return list_playbook_revisions.execute(
            workspace_id, HISTORY_PAGE_SIZE, before, board_id=board.id
        )

    current = get_playbook.execute(workspace_id, board_id=board.id)
    return _history(request, _playbook_page(board), history, current)


@require_GET
def playbook_version_view(request: HttpRequest, board_id: int, version: int) -> HttpResponse:
    board = _board(request, board_id)
    try:
        change = get_playbook_change.execute(
            current_workspace_id(request), version, board_id=board.id
        )
    except RevisionNotFound as exc:
        raise Http404(str(exc)) from exc
    return _version(request, _playbook_page(board), change)


@require_POST
def playbook_restore_view(request: HttpRequest, board_id: int, version: int) -> HttpResponse:
    board = _board(request, board_id)
    workspace_id = current_workspace_id(request)

    def revert(to_version: int, base_version: int, actor: Actor) -> SaveResult:
        return revert_playbook.execute(
            workspace_id, to_version, base_version=base_version, actor=actor, board_id=board.id
        )

    return _restore(request, _playbook_page(board), version, revert)


# ---- a board's "Keep it running" instruction (K438) -------------------------

KEEP = Document.KEEP_RUNNING


def _person(request: HttpRequest, mine: bool) -> int | None:
    """Whose layer: the signed-in person's for `mine` (K438.2), never an id
    from the request, so nobody opens another person's; else the board's."""
    return current_actor(request).id if mine else None


@require_GET
def keep_running_view(request: HttpRequest, board_id: int, mine: bool = False) -> HttpResponse:
    board = _board(request, board_id)
    workspace_id = current_workspace_id(request)
    me = current_actor(request).id
    revision = get_playbook.execute(
        workspace_id, board_id=board.id, document=KEEP, person_id=_person(request, mine)
    )
    context: dict[str, object] = {}
    if not mine:
        # The board's page says where the person's own layer is, and its version.
        context["mine"] = get_playbook.execute(
            workspace_id, board_id=board.id, document=KEEP, person_id=me
        )
    return _read(request, _keep_running_page(board, mine), revision, context)


@require_http_methods(["GET", "POST"])
def keep_running_edit_view(request: HttpRequest, board_id: int, mine: bool = False) -> HttpResponse:
    """Edit, and the read page's "Reset to default": a save of an empty text."""
    board = _board(request, board_id)
    workspace_id = current_workspace_id(request)
    person_id = _person(request, mine)

    def save(content: str, base_version: int, actor: Actor) -> SaveResult:
        return update_playbook.execute(
            workspace_id,
            content,
            base_version=base_version,
            actor=actor,
            board_id=board.id,
            document=KEEP,
            person_id=person_id,
        )

    def current() -> Revision | None:
        return get_playbook.execute(
            workspace_id, board_id=board.id, document=KEEP, person_id=person_id
        )

    return _edit(request, _keep_running_page(board, mine), current, save)


@require_GET
def keep_running_history_view(
    request: HttpRequest, board_id: int, mine: bool = False
) -> HttpResponse:
    board = _board(request, board_id)
    workspace_id = current_workspace_id(request)
    person_id = _person(request, mine)

    def history(before: int | None) -> list[RevisionSummary]:
        return list_playbook_revisions.execute(
            workspace_id,
            HISTORY_PAGE_SIZE,
            before,
            board_id=board.id,
            document=KEEP,
            person_id=person_id,
        )

    current = get_playbook.execute(
        workspace_id, board_id=board.id, document=KEEP, person_id=person_id
    )
    return _history(request, _keep_running_page(board, mine), history, current)


@require_GET
def keep_running_version_view(
    request: HttpRequest, board_id: int, version: int, mine: bool = False
) -> HttpResponse:
    board = _board(request, board_id)
    try:
        change = get_playbook_change.execute(
            current_workspace_id(request),
            version,
            board_id=board.id,
            document=KEEP,
            person_id=_person(request, mine),
        )
    except RevisionNotFound as exc:
        raise Http404(str(exc)) from exc
    return _version(request, _keep_running_page(board, mine), change)


@require_POST
def keep_running_restore_view(
    request: HttpRequest, board_id: int, version: int, mine: bool = False
) -> HttpResponse:
    board = _board(request, board_id)
    workspace_id = current_workspace_id(request)
    person_id = _person(request, mine)

    def revert(to_version: int, base_version: int, actor: Actor) -> SaveResult:
        return revert_playbook.execute(
            workspace_id,
            to_version,
            base_version=base_version,
            actor=actor,
            board_id=board.id,
            document=KEEP,
            person_id=person_id,
        )

    return _restore(request, _keep_running_page(board, mine), version, revert)


# ---- an agent's role (K44.4) -------------------------------------------------


def _role(request: HttpRequest, board_id: int, agent_id: int) -> tuple[AgentRole, "Board"]:
    """The role of an agent of the board of the URL, and that board; 404
    for an unknown agent, one of another workspace (same answer, no
    probing) or of another board."""
    workspace_id = current_workspace_id(request)
    try:
        if get_agent.execute(agent_id).board_id != board_id:
            raise AgentNotFound()
        role = get_agent_role.execute(workspace_id, agent_id)
    except AgentNotFound as exc:
        raise Http404(str(exc)) from exc
    return role, _board(request, board_id)


@require_GET
def old_role_view(request: HttpRequest, agent_id: int, rest: str = "") -> HttpResponse:
    """An agent's role pages before K409.2, under /agents/<id>/role/: they
    moved under the agent's page, in its board's settings."""
    try:
        board_id = get_agent.execute(agent_id).board_id
    except AgentNotFound as exc:
        raise Http404(str(exc)) from exc
    return redirect(reverse("playbooks:role", args=[board_id, agent_id]) + rest, permanent=True)


@require_GET
def role_view(request: HttpRequest, board_id: int, agent_id: int) -> HttpResponse:
    role, board = _role(request, board_id, agent_id)
    return _read(request, _role_page(role, board), role.revision)


@require_http_methods(["GET", "POST"])
def role_edit_view(request: HttpRequest, board_id: int, agent_id: int) -> HttpResponse:
    role, board = _role(request, board_id, agent_id)
    workspace_id = current_workspace_id(request)

    def current() -> Revision | None:
        return get_agent_role.execute(workspace_id, agent_id).revision

    def save(content: str, base_version: int, actor: Actor) -> SaveResult:
        return update_agent_role.execute(
            workspace_id, agent_id, content, base_version=base_version, actor=actor
        )

    return _edit(request, _role_page(role, board), current, save)


@require_GET
def role_history_view(request: HttpRequest, board_id: int, agent_id: int) -> HttpResponse:
    role, board = _role(request, board_id, agent_id)
    workspace_id = current_workspace_id(request)

    def history(before: int | None) -> list[RevisionSummary]:
        return list_agent_role_revisions.execute(workspace_id, agent_id, HISTORY_PAGE_SIZE, before)

    return _history(request, _role_page(role, board), history, role.revision)


@require_GET
def role_version_view(
    request: HttpRequest, board_id: int, agent_id: int, version: int
) -> HttpResponse:
    role, board = _role(request, board_id, agent_id)
    try:
        change = get_agent_role_change.execute(current_workspace_id(request), agent_id, version)
    except RevisionNotFound as exc:
        raise Http404(str(exc)) from exc
    return _version(request, _role_page(role, board), change)


@require_POST
def role_restore_view(
    request: HttpRequest, board_id: int, agent_id: int, version: int
) -> HttpResponse:
    role, board = _role(request, board_id, agent_id)
    workspace_id = current_workspace_id(request)

    def revert(to_version: int, base_version: int, actor: Actor) -> SaveResult:
        return revert_agent_role.execute(
            workspace_id, agent_id, to_version, base_version=base_version, actor=actor
        )

    return _restore(request, _role_page(role, board), version, revert)
