from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import cached_property
from typing import TYPE_CHECKING, cast
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.http.response import HttpResponseBase
from django.shortcuts import redirect, render
from django.template.defaultfilters import pluralize
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from apps.agents.domain.connect_apps import CONNECT_APPS, ConnectApp
from apps.agents.usecases import check_reach, list_agents
from apps.boards.domain.access import ApartAccess, BoardAccess, BoardVisibility, team_for
from apps.boards.domain.archiving import board_after, is_archivable
from apps.boards.domain.board_build import (
    BoardBuild,
    announcement,
    build_key,
    build_steps,
    is_complete,
)
from apps.boards.domain.board_rows import manage_page
from apps.boards.domain.board_view import BoardView
from apps.boards.domain.card_fields import (
    MAX_ON_CARD,
    TYPE_LABELS,
    FieldInput,
    FieldSpec,
    FieldType,
    with_field_moved,
    with_field_on_card,
    without_field,
)
from apps.boards.domain.column_edits import order_with_move
from apps.boards.domain.entities import BoardData, RemovedColumn
from apps.boards.domain.exceptions import (
    AccessChangeNotAllowed,
    BoardArchived,
    BoardError,
    BoardNameAlreadyTaken,
    BoardNotFound,
    ColumnNotFound,
    InvalidBoardName,
    InvalidKeyPrefix,
    LastActiveBoard,
    LastPrivateMember,
    NotAWorkspacePerson,
    RemovedFieldRetyped,
    TeamNotAvailable,
    TeamRequired,
    UnknownBoardTemplate,
)
from apps.boards.domain.links import board_path, card_path
from apps.boards.domain.onboarding import start_message
from apps.boards.domain.process_models import PROCESS_MODELS, process_model
from apps.boards.domain.setup_banner import SetupBanner, resume_step, with_setup_news
from apps.boards.domain.templates import BoardTemplate, board_template
from apps.boards.forms import (
    BoardForm,
    BoardLiveForm,
    BoardMemberForm,
    BoardSearchForm,
    CardFieldEditForm,
    CardFieldForm,
    ColumnNameForm,
    ColumnOrderForm,
    ColumnTriggerForm,
    ManageBoardsForm,
    RemoveColumnForm,
    VisibilityForm,
    WelcomeBoardForm,
    parse_board_view,
)
from apps.boards.usecases import (
    add_board_member,
    add_column,
    create_board,
    get_board,
    get_board_access,
    get_column,
    get_first_agent_card,
    get_new_board_teams,
    get_setup_banner,
    get_watch_key,
    keep_it_running,
    list_apart_access,
    list_archived_boards,
    list_board_fields,
    list_board_rows,
    list_board_templates,
    list_boards,
    list_columns,
    remove_board_member,
    remove_column,
    rename_column,
    reorder_columns,
    set_board_fields,
    set_board_visibility,
    set_column_trigger,
    update_board,
)
from apps.integrations.usecases import list_integrations
from apps.oauth.domain.discovery import connect_address
from apps.oauth.usecases import list_oauth_connections
from apps.playbooks.domain.entities import Document
from apps.playbooks.usecases import get_playbook
from apps.tasks.domain.agents_chip import agents_chip, refresh_at
from apps.tasks.domain.cards import TaskCard, next_stall
from apps.tasks.domain.field_filter_query import describe, query_pairs
from apps.tasks.domain.field_filters import FieldFilter, TaskIds
from apps.tasks.domain.search import matches_search
from apps.tasks.domain.subtasks import folded_note, hidden_note, is_top_level
from apps.tasks.domain.tags import TagSummary, labels_on_board, matches_any_label
from apps.tasks.domain.waiting import WaitingOnYou
from apps.tasks.usecases import (
    get_board_summary,
    get_board_version,
    get_live_changes,
    list_archived_tasks,
    list_my_mentions,
    list_task_cards,
    list_waiting,
)
from apps.tasks.views import find_task_or_404, task_modal_context
from core.canonical import redirect_to_canonical
from core.ids import parse_positive_id
from core.last_board import last_board_id, remember_board
from core.workspace import (
    current_actor,
    current_viewer,
    current_workspace_id,
    reachable_board_ids,
)

if TYPE_CHECKING:
    from apps.boards.models import Board, Column

# As in the v6 prototype (SEARCH_MIN): with fewer boards the list is short
# enough to scan, and a search box would only add a tab stop.
SWITCHER_SEARCH_FROM = 4
# K180: a board created from the form opens its agents chip's popover once.
# The session names that board until its page has been shown.
NEW_BOARD_SESSION_KEY = "agents_chip_auto_open"
# K157.5: the toast the next board page shows once after an archive ("Undo")
# or a restore: {"text": ..., "undo_board_id": <id> or None, "restored": bool}.
# A restore also highlights the board's name for 300 ms (K157.6).
BOARD_TOAST_SESSION_KEY = "board_toast"
# K320: the AI app the person picked on the assistant's connect step, so
# the board's setup banner can bring them back to it.
WELCOME_APP_SESSION_KEY = "welcome_app"
# The assistant's step each banner button opens (domain/setup_banner.py).
SETUP_RESUME_ROUTES = {
    "app": "boards:welcome",
    "connect": "boards:welcome_connect",
    "talk": "boards:welcome_talk",
}
# The v6 prototype's "New board" modal starts on Blank.
PRESELECTED_TEMPLATE = "blank"
# Each template card's icon color (v6 TPL), from the agent palette tokens.
TEMPLATE_COLORS = {
    "prospecting": "--agent-orange",
    "dev": "--agent-blue",
    "marketing": "--agent-violet",
    "activities": "--agent-green",
    "blank": "--agent-slate",
    "support": "--agent-indigo",
    "accounts_payable": "--agent-olive",
    "recruiting": "--agent-pink",
}


@dataclass(frozen=True)
class ColumnView:
    """One column as the board template draws it: its cards, the other
    columns its tasks could move to on removal, and the whole board order
    each "Move left/right" button posts (None at the board's ends)."""

    column: "Column"
    tasks: list[TaskCard]
    others: list["Column"]
    order_left: str | None
    order_right: str | None
    hide_subtasks: bool = False
    # Integrations sending new tasks here (K134): removing the column asks
    # where they go, as it does for its tasks.
    integration_count: int = 0
    # Labels the viewer is filtering by (K158.3). Empty means the whole column.
    active_labels: frozenset[int] = frozenset()
    # The tasks the card field filter leaves (K276.2); None without one.
    field_match: TaskIds | None = None
    # The search box's text (K443); empty means no search.
    q: str = ""

    @cached_property
    def subtask_ids(self) -> frozenset[int]:
        """The subtasks "Hide subtasks" hides, or would hide (K82). A done
        one is already folded into its parent (K54), so it is not one of
        them. cached_property writes the instance __dict__ directly, so it
        works on a frozen dataclass."""
        return frozenset(t.id for t in self.tasks if not t.folded and not is_top_level(t.parent_id))

    @property
    def filtered_ids(self) -> frozenset[int]:
        """The subtasks hidden now: none unless Hide subtasks is on."""
        return self.subtask_ids if self.hide_subtasks else frozenset()

    @property
    def unfiltered_visible_count(self) -> int:
        """Cards the column shows before the label filter: a done subtask is
        inside its parent (K54), a hidden one not at all (K82)."""
        return sum(not task.folded for task in self.tasks) - len(self.filtered_ids)

    @property
    def filtering(self) -> bool:
        """Whether a label, card field filter or search narrows the column."""
        return bool(self.active_labels) or self.field_match is not None or bool(self.q)

    def _passes(self, task: TaskCard) -> bool:
        """Any selected label (OR), and every field filter (AND, K276.2),
        and the search (K443)."""
        labeled = not self.active_labels or matches_any_label(
            [tag.id for tag in task.tags], self.active_labels
        )
        return (
            labeled
            and (self.field_match is None or self.field_match.passes(task.id))
            and matches_search(self.q, task.key, task.title)
        )

    @property
    def visible_count(self) -> int:
        """The column's count. With a label or field filter, only the cards
        that pass it; otherwise the same cards as unfiltered_visible_count."""
        if not self.filtering:
            return self.unfiltered_visible_count
        hidden = self.filtered_ids
        return sum(
            not task.folded and task.id not in hidden and self._passes(task) for task in self.tasks
        )

    @cached_property
    def filtered_out_ids(self) -> frozenset[int]:
        """Cards kept in the column as empty places so a drag's index stays
        the card's position, but not drawn: the label or field filter
        leaves them out."""
        if not self.filtering:
            return frozenset()
        hidden = self.filtered_ids
        return frozenset(
            task.id
            for task in self.tasks
            if not task.folded and task.id not in hidden and not self._passes(task)
        )

    @property
    def removal_target_label(self) -> str:
        """The label of the removal's target picker; empty when the column
        has nothing to move, so no picker is drawn."""
        things = [
            f"{count} {noun}{pluralize(count)}"
            for count, noun in ((len(self.tasks), "task"), (self.integration_count, "integration"))
            if count
        ]
        if not things:
            return ""
        verb = "Send" if not self.tasks else "Move"
        return f"{verb} its {' and '.join(things)} to"

    @property
    def folded_note(self) -> str:
        folded = sum(task.folded for task in self.tasks)
        return folded_note(folded) if folded else ""

    @property
    def hidden_note(self) -> str:
        hidden = len(self.filtered_ids)
        return hidden_note(hidden) if hidden else ""


def _order(ids: list[int], column_id: int, offset: int) -> str | None:
    order = order_with_move(ids, column_id, offset)
    return None if order is None else ",".join(map(str, order))


def _columns_with_tasks(
    workspace_id: int,
    board_id: int,
    cards: list[TaskCard],
    *,
    hide_subtasks: bool,
    active_labels: frozenset[int] | None = None,
    field_match: TaskIds | None = None,
    q: str = "",
) -> list[ColumnView]:
    """Presentation only: both use cases already return them in board order."""
    tasks_by_column: dict[int, list[TaskCard]] = defaultdict(list)
    for task in cards:
        tasks_by_column[task.column_id].append(task)
    columns = list_columns.execute(workspace_id, board_id)
    ids = [column.pk for column in columns]
    # Within the board, without board_id: the page already checked the
    # board, and list_integrations with board_id would check it again (one
    # query more).
    integrations = Counter(
        integration.column_id
        for integration in list_integrations.execute(workspace_id, within={board_id})
    )
    return [
        ColumnView(
            column,
            tasks_by_column[column.pk],
            [other for other in columns if other.pk != column.pk],
            _order(ids, column.pk, -1),
            _order(ids, column.pk, 1),
            hide_subtasks,
            integrations[column.pk],
            active_labels or frozenset(),
            field_match,
            q,
        )
        for column in columns
    ]


def _with_waiting_counts(boards: list["Board"], waiting: WaitingOnYou) -> list[tuple["Board", int]]:
    """Pair each board with its 'Waiting on you' count for the switcher
    badge (presentation only: the use case already counts per board)."""
    counts = waiting.count_by_board
    return [(board, counts.get(board.pk, 0)) for board in boards]


def _switcher_groups(
    boards: list["Board"], waiting: WaitingOnYou, apart: ApartAccess
) -> dict[str, object]:
    """The switcher's lists (K395.6, K398.5): the boards the person opens as
    a member, as one of its team or as anyone in the workspace; then the
    private boards of their teams they open only as a leader ("Leader
    access"); then, for an Owner, the boards they open only as an Owner
    ("Owner access")."""
    paired = _with_waiting_counts(boards, waiting)
    return {
        "boards": [item for item in paired if item[0].pk not in apart.owner | apart.leader],
        "leader_boards": [item for item in paired if item[0].pk in apart.leader],
        "owner_boards": [item for item in paired if item[0].pk in apart.owner],
    }


def _label_query_is_canonical(request: HttpRequest, active: tuple[int, ...]) -> bool:
    """True when `labels` is absent, or one comma-list of this board's ids
    in board order. Anything else (a foreign id, a word, repeated keys) is
    rewritten to that form so a shared link cannot leak another board."""
    raw = request.GET.getlist("labels")
    if not active:
        return not raw
    return raw == [",".join(str(label_id) for label_id in active)]


@dataclass(frozen=True)
class LabelChoice:
    """One row of Filter by label, and the URL that toggles it."""

    id: int
    name: str
    color: str
    count: int
    selected: bool
    url: str


def _shown_label_counts(columns: list[ColumnView]) -> Counter[int]:
    """How many cards the board is showing (before the label filter) carry
    each label. Archived cards are already absent; a folded or hidden
    subtask is not a card on the board."""
    counts: Counter[int] = Counter()
    for column in columns:
        hidden = column.filtered_ids
        for task in column.tasks:
            if task.folded or task.id in hidden:
                continue
            for tag in task.tags:
                counts[tag.id] += 1
    return counts


def _label_choices(
    path: str,
    labels: list[TagSummary] | tuple[TagSummary, ...],
    counts: Counter[int],
    view: BoardView,
) -> list[LabelChoice]:
    """Each label's toggle URL, in board order. Selecting adds the id;
    clearing removes it. The other selected ids and the rest of `view`
    (the board's canonical one) stay."""
    order = [label.id for label in labels]
    chosen = set(view.label_ids)
    choices: list[LabelChoice] = []
    for label in labels:
        if label.id in chosen:
            nxt = tuple(
                label_id for label_id in order if label_id in chosen and label_id != label.id
            )
        else:
            nxt = tuple(
                label_id for label_id in order if label_id in chosen or label_id == label.id
            )
        choices.append(
            LabelChoice(
                id=label.id,
                name=label.name,
                color=label.color,
                count=counts[label.id],
                selected=label.id in chosen,
                url=path + replace(view, label_ids=nxt).query(),
            )
        )
    return choices


# The conditions "+ Add field filter" offers by field type (Design, K276):
# the first is the one a new filter starts on. The values are Condition's.
_RANGE = (("range", "Between…"), ("set", "Has a value"), ("empty", "Is empty"))
_TEXT = (("has", "Contains…"), ("set", "Has a value"), ("empty", "Is empty"))
_CONDITIONS = {
    FieldType.SELECT: (("in", "Is any of…"), ("set", "Has a value"), ("empty", "Is empty")),
    FieldType.NUMBER: _RANGE,
    FieldType.DATE: _RANGE,
    FieldType.TEXT: _TEXT,
    FieldType.LONG_TEXT: _TEXT,
    FieldType.URL: _TEXT,
}


@dataclass(frozen=True)
class FieldFilterChoice:
    """One card field in the Filter menu (K276.2): its filter, if on, with
    the chip's text and the URL that removes it, and its Apply form's
    conditions and the rest of the view the form keeps as hidden inputs."""

    spec: FieldSpec
    active: FieldFilter | None
    summary: str
    remove_url: str
    keep: list[tuple[str, str]]

    @property
    def conditions(self) -> tuple[tuple[str, str], ...]:
        return _CONDITIONS[self.spec.type]

    @property
    def condition(self) -> str:
        """The radio checked: the filter's, or the first for a new one."""
        return self.active.condition.value if self.active else self.conditions[0][0]


def _field_choices(
    path: str,
    fields: tuple[FieldSpec, ...],
    filters: tuple[FieldFilter, ...],
    view: BoardView,
) -> list[FieldFilterChoice]:
    by_key = {f.spec.key: f for f in filters}
    today = timezone.localdate()
    choices = []
    for spec in fields:
        others = replace(
            view, field_pairs=tuple(query_pairs([f for f in filters if f.spec.key != spec.key]))
        )
        active = by_key.get(spec.key)
        choices.append(
            FieldFilterChoice(
                spec=spec,
                active=active,
                summary=describe(active, today) if active else "",
                remove_url=path + others.query(),
                keep=others.pairs(),
            )
        )
    return choices


def _board_context(
    workspace_id: int,
    board_id: int,
    person_id: int,
    *,
    view: BoardView,
    within: set[int],
    filter_path: str = "",
) -> dict[str, object]:
    """The board page's context for `view` as the request sent it
    (parse_board_view). Its URLs carry the board's canonical view. The
    switcher, the counters and the mentions only show the boards `within`
    (K395.4: the boards the person opens)."""
    try:
        board = get_board.execute(workspace_id, board_id)
        # Read before the rest: a change committed while the page renders
        # then shows up at the next poll instead of being missed (K38).
        live = get_board_version.execute(workspace_id, board_id)
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    boards = list_boards.execute(workspace_id, within=within)
    # K413: what asks someone else is not "Waiting on you".
    waiting = list_waiting.execute(workspace_id, within=within).for_person(person_id)
    apart = list_apart_access.execute(workspace_id, person_id)
    loaded = list_task_cards.with_labels(workspace_id, board.pk, view.field_query())
    active = labels_on_board(view.label_ids, [label.id for label in loaded.labels])
    canonical = BoardView(
        view.hide_subtasks, active, tuple(query_pairs(loaded.field_filters)), view.q
    )
    hide_subtasks = canonical.hide_subtasks
    columns = _columns_with_tasks(
        workspace_id,
        board.pk,
        loaded.cards,
        hide_subtasks=hide_subtasks,
        active_labels=frozenset(active),
        field_match=loaded.field_match,
        q=canonical.q,
    )
    path = filter_path or board_path(board.pk, board.name)
    # K180: the same use case as the MCP get_board_summary (ADR-001).
    summary = get_board_summary.execute(workspace_id, board.pk)
    now = timezone.now()
    return {
        "agents_chip": agents_chip(summary, now),
        "agents_refresh_at": refresh_at(summary, now),
        "board": board,
        "archived_count": len(list_archived_tasks.execute(workspace_id, board.pk)),
        "columns": columns,
        "hide_subtasks": hide_subtasks,
        "view_query": canonical.query(),
        "hidden_note": hidden_note(sum(len(c.filtered_ids) for c in columns)),
        "stalls_at": next_stall(loaded.cards),
        **_switcher_groups(boards, waiting, apart),
        # K395.6: an Owner on a board nothing else opens for them.
        "owner_only": board.pk in apart.owner,
        # K398.5: a leader on a private board of their team they are not on.
        "leader_only": board.pk in apart.leader,
        "show_search": len(boards) >= SWITCHER_SEARCH_FROM,
        "waiting": waiting.seen_from(board.pk),
        # K115.5: the top bar's @ button, mentions from every board.
        "mentions_panel": list_my_mentions.execute(workspace_id, person_id, within=within),
        "live": live,
        # The WebSocket exists only with a channel layer (REDIS_URL in
        # production, config/asgi.py); without it the page just polls.
        "live_socket": bool(settings.CHANNEL_LAYERS),
        "label_choices": _label_choices(
            path, loaded.labels, _shown_label_counts(columns), canonical
        ),
        "board_view": canonical,
        "field_pairs": canonical.field_pairs,
        "field_filter_count": len(loaded.field_filters),
        "field_choices": _field_choices(path, loaded.fields, loaded.field_filters, canonical),
        "filtering": bool(active) or bool(loaded.field_filters) or bool(canonical.q),
        "matched_count": sum(column.visible_count for column in columns),
        "card_total": sum(column.unfiltered_visible_count for column in columns),
        # One Filter menu holds every filter (K160, K276.2): Clear drops them
        # all, and the badge counts each label, each field and Hide
        # subtasks as one filter. The search is not one (K443): it stays.
        "clear_filter_url": path + BoardView(q=canonical.q).query(),
        "search_keep": replace(canonical, q="").pairs(),
        "filter_count": len(active) + len(loaded.field_filters) + int(hide_subtasks),
        "subtasks_toggle_url": path + replace(canonical, hide_subtasks=not hide_subtasks).query(),
        "subtask_count": sum(len(column.subtask_ids) for column in columns),
        "filter_path": path,
    }


def _redirect_uncanonical_view(
    request: HttpRequest, context: dict[str, object]
) -> HttpResponse | None:
    """A `labels` query that is not this board's ids, in board order, becomes
    that query. Invalid and foreign ids disappear instead of 500ing or
    rendering another board's label. Likewise the `f.` parameters (K276.2):
    what the board cannot filter on is dropped, the rest canonical."""
    canonical = cast(BoardView, context["board_view"])
    if _label_query_is_canonical(request, canonical.label_ids) and (
        parse_board_view(request).field_pairs == canonical.field_pairs
    ):
        return None
    return redirect(request.path + canonical.query())


def _setup_banner_context(
    request: HttpRequest, workspace_id: int, since: int | None = None
) -> dict[str, object]:
    """The setup banner (K320) and where its button goes: the same read an
    agent has over MCP (get_setup_banner), plus the app this session
    picked in the assistant."""
    banner = get_setup_banner.execute(workspace_id, since)
    return {
        "setup_banner": banner,
        "setup_workspace_id": workspace_id,
        "setup_resume_url": _setup_resume_url(request, banner),
    }


def _setup_resume_url(request: HttpRequest, banner: SetupBanner | None) -> str:
    if banner is None:
        return ""
    picked = request.session.get(WELCOME_APP_SESSION_KEY)
    app = picked if picked in _WELCOME_APPS else None
    query = {"app": app, "from": "banner"} if app else {"from": "banner"}
    route = SETUP_RESUME_ROUTES[resume_step(banner.stage, app)]
    return f"{reverse(route)}?{urlencode(query)}"


def _board_page(workspace_id: int, board_id: int) -> str:
    """The board's friendly page (K345), so a redirect lands there at once."""
    board = get_board.execute(workspace_id, board_id)
    return board_path(board.pk, board.name)


def _board_or_404(workspace_id: int, board_id: int) -> "Board":
    try:
        return get_board.execute(workspace_id, board_id)
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc


def _archived_summary(
    request: HttpRequest, workspace_id: int, board: "Board"
) -> HttpResponse | None:
    """An archived board's page (K157.6): what it holds, who archived it
    and "Restore board", in place of the board. None for an active board.
    Its old links (board, task) land here; there is no read-only board."""
    board_id = board.pk
    if board.archived_at is None:
        return None
    archived = next(
        (b for b in list_archived_boards.execute(workspace_id, within={board_id})), None
    )
    if archived is None:  # Restored since get_board read it.
        return redirect(board_path(board.pk, board.name))
    context = {
        "board": archived,
        "columns": len(list_columns.execute(workspace_id, board_id)),
        "agents": len(list_agents.execute(workspace_id, board_id, within={board_id})),
        "integrations": len(list_integrations.execute(workspace_id, board_id, within={board_id})),
    }
    return render(request, "boards/archived_board.html", context)


@require_GET
def archived_boards_view(request: HttpRequest) -> HttpResponse:
    """The old "Archived boards" page (K157.6): its list is the "Boards"
    area's Archived tab since K403.2, where old links land."""
    return redirect(_archived_tab())


def _archived_tab() -> str:
    """The "Boards" area's Archived tab (K403.2)."""
    return f"{reverse('boards:manage')}?tab=archived"


@require_GET
def manage_boards_view(request: HttpRequest) -> HttpResponse:
    """The "Boards" area (K403): every board the person opens, active or
    archived, with who it opens to and why they open it, through the same
    use case as the MCP `list_boards` tool. The query string picks the tab
    and filters; the board open in this browser comes first as Current."""
    rows = list_board_rows.execute(current_viewer(request))
    board_filter = ManageBoardsForm(request.GET).board_filter()
    page = manage_page(rows, board_filter, current_id=last_board_id(request))
    return render(request, "boards/manage.html", {"page": page, "filter": board_filter})


@require_GET
def board_view(request: HttpRequest, board_id: int) -> HttpResponseBase:
    workspace_id = current_workspace_id(request)
    board = _board_or_404(workspace_id, board_id)
    moved = redirect_to_canonical(request, board_path(board.pk, board.name))
    if moved is not None:
        return moved
    summary = _archived_summary(request, workspace_id, board)
    if summary is not None:
        return summary
    context = _board_context(
        workspace_id,
        board_id,
        current_actor(request).id,
        view=parse_board_view(request),
        within=reachable_board_ids(request),
        filter_path=request.path,
    )
    remember_board(request, board_id)
    redirected = _redirect_uncanonical_view(request, context)
    if redirected is not None:
        return redirected
    context["agents_chip_auto_open"] = request.session.pop(NEW_BOARD_SESSION_KEY, None) == board_id
    context.update(_setup_banner_context(request, workspace_id))
    context["board_toast"] = request.session.pop(BOARD_TOAST_SESSION_KEY, None)
    return render(request, "boards/board.html", context)


@require_GET
def board_live_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """The open board's poll (K38): 204 when the board still has the
    version the page shows (`v`), else its content and the Waiting counter
    to swap in, with what others changed after `since` read out for the
    live region (K39) and the cards they changed after `seen` to outline
    (K40). Either way the headers carry the version and the
    timeline cursor, through the same use case as the MCP
    `get_board_version` tool. A board outside the workspace is a bare 404,
    so the poll learns nothing about it."""
    form = BoardLiveForm(request.GET)
    if not form.is_valid():
        return HttpResponseBadRequest("Give v as a version and since as a cursor of the board.")
    workspace_id = current_workspace_id(request)
    since = form.cleaned_data["since"]
    try:
        version = get_board_version.execute(workspace_id, board_id)
        if version.version == form.cleaned_data["v"]:
            response = HttpResponse(status=204)
        else:
            context = _board_context(
                workspace_id,
                board_id,
                current_actor(request).id,
                view=parse_board_view(request),
                within=reachable_board_ids(request),
            )
            changes = None
            if since is not None:
                actor, seen = current_actor(request), form.cleaned_data["seen"]
                changes = get_live_changes.execute(workspace_id, board_id, since, actor, seen)
            context.update(_setup_banner_context(request, workspace_id, since))
            if changes is not None:
                context["live_announcement"] = with_setup_news(
                    changes.announcement, cast(SetupBanner | None, context["setup_banner"])
                )
            response = render(request, "boards/_live.html", context)
            if changes is not None:
                # Ids only: always safe in a header (K40).
                response["X-Board-Changed-Tasks"] = ",".join(map(str, changes.task_ids))
    except BoardNotFound:
        return HttpResponse(status=404)
    response["X-Board-Version"] = version.version
    response["X-Board-Cursor"] = str(version.cursor)
    return response


@require_GET
def board_task_view(request: HttpRequest, board_id: int, task_id: int) -> HttpResponseBase:
    """The task's deep link (#15): the board with the task modal open, so
    the URL can be shared and reloaded. Any other spelling of it (numeric,
    a stale slug, K345) and a task of another board of the workspace go to
    its friendly URL, only after the task was found in the workspace."""
    workspace_id = current_workspace_id(request)
    task = find_task_or_404(workspace_id, task_id)
    board = _board_or_404(workspace_id, task.board_id)
    card = card_path(board.pk, board.name, task.id, task.key, task.title)
    moved = redirect_to_canonical(request, card)
    if moved is not None:
        return moved
    board_id = board.pk
    summary = _archived_summary(request, workspace_id, board)
    if summary is not None:
        return summary
    context = {
        **_board_context(
            workspace_id,
            board_id,
            current_actor(request).id,
            view=parse_board_view(request),
            within=reachable_board_ids(request),
            filter_path=request.path,
        ),
        **task_modal_context(request, workspace_id, task),
        **_setup_banner_context(request, workspace_id),
    }
    remember_board(request, board_id)
    redirected = _redirect_uncanonical_view(request, context)
    if redirected is not None:
        return redirected
    return render(request, "boards/board.html", context)


@require_GET
def switcher_options_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """htmx partial: the switcher's board list filtered by the search box.
    `board_id` is only the board to mark as current."""
    form = BoardSearchForm(request.GET)
    if not form.is_valid():
        return HttpResponseBadRequest("Search must be at most 80 characters.")
    workspace_id, within = current_workspace_id(request), reachable_board_ids(request)
    boards = list_boards.execute(workspace_id, form.cleaned_data["q"], within=within)
    person_id = current_actor(request).id
    waiting = list_waiting.execute(workspace_id, within=within).for_person(person_id)
    apart = list_apart_access.execute(workspace_id, person_id)
    context = {**_switcher_groups(boards, waiting, apart), "current_id": board_id}
    return render(request, "boards/_switcher_options.html", context)


@require_POST
def column_trigger_view(request: HttpRequest, column_id: int) -> HttpResponse:
    """Mark or unmark a trigger column, through the same use case as the MCP
    `set_column_trigger` tool. Back to the board."""
    form = ColumnTriggerForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Give is_trigger as true or false.")
    try:
        column = set_column_trigger.execute(
            current_workspace_id(request),
            column_id,
            is_trigger=form.cleaned_data["is_trigger"],
            actor=current_actor(request),
        )
    except ColumnNotFound as exc:
        raise Http404(str(exc)) from exc
    return redirect(_board_page(current_workspace_id(request), column.board_id))


def _is_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def _template_cards() -> list[tuple[BoardTemplate, str]]:
    return [(t, TEMPLATE_COLORS[t.key]) for t in list_board_templates.execute()]


def _new_board_response(
    request: HttpRequest, context: dict[str, object], status: int = 200
) -> HttpResponse:
    """With htmx, the dialog when the switcher's "+ New board" loads it and
    the form alone when it comes back with an error (swapped inside the open
    dialog). Without htmx, the full page (the empty home, or no JS)."""
    context = {"templates": _template_cards(), **_new_board_teams(request), **context}
    if not _is_htmx(request):
        return render(request, "boards/new_board.html", context, status=status)
    if request.method == "GET":
        return render(request, "boards/_new_board_dialog.html", context)
    context["in_dialog"] = True
    return render(request, "boards/_new_board_form.html", context, status=status)


def _chosen_visibility(raw: str) -> BoardVisibility:
    """The form's "Who can open it": private or team only when asked for,
    else the workspace (the default, K395.6)."""
    if raw in (BoardVisibility.PRIVATE, BoardVisibility.TEAM):
        return BoardVisibility(raw)
    return BoardVisibility.WORKSPACE


def _new_board_teams(request: HttpRequest) -> dict[str, object]:
    """The form's teams (K398.5): the person's (all for an Owner), and Team
    with their team checked when they are in exactly one."""
    choice = get_new_board_teams.execute(current_workspace_id(request), current_actor(request).id)
    preselected = choice.preselected is not None
    return {
        "teams": choice.teams,
        "team": choice.preselected,
        "visibility": BoardVisibility.TEAM.value if preselected else None,
    }


def _created(request: HttpRequest, board_id: int) -> HttpResponse:
    request.session[NEW_BOARD_SESSION_KEY] = board_id
    url = _board_page(current_workspace_id(request), board_id)
    if _is_htmx(request):
        return HttpResponse(headers={"HX-Redirect": url})
    return redirect(url)


# The onboarding assistant (K189, option C "AI first"): connect the AI app,
# send it one sentence, and it builds the board; "Make a board myself" is the
# way out without one. One question per screen, each its own GET, so Back,
# refresh and 360px work without JS. Its only write is create_board, the
# same use case as the MCP tool (ADR-001); the rest is the AI's, over MCP.
WELCOME_STEPS = (1, 2, 3)
_WELCOME_APPS = {app.key: app for app in CONNECT_APPS}
# "Make a board myself" starts on the model for any kind of work.
WELCOME_DEFAULT_AREA = "generic"


def _welcome_app(request: HttpRequest) -> ConnectApp | None:
    return _WELCOME_APPS.get(request.GET.get("app", ""))


@require_GET
def welcome_app_view(request: HttpRequest) -> HttpResponse:
    app = _welcome_app(request)
    context = {
        "step": 1,
        "steps": WELCOME_STEPS,
        "apps": CONNECT_APPS,
        "picked": (app or CONNECT_APPS[0]).key,
    }
    return render(request, "boards/welcome/app.html", context)


@require_GET
# The page checks the same URL for the connection (204 until there is one):
# a cache must not serve one answer for the other.
@vary_on_headers("HX-Request")
def welcome_connect_view(request: HttpRequest) -> HttpResponse:
    app = _welcome_app(request)
    if app is None:
        return redirect("boards:welcome")
    connections = list_oauth_connections.execute(current_workspace_id(request))
    if _is_htmx(request) and not connections:
        return HttpResponse(status=204)
    request.session[WELCOME_APP_SESSION_KEY] = app.key
    context = {
        "step": 2,
        "steps": WELCOME_STEPS,
        "app": app,
        # The newest connection: the one the person just approved.
        "connected": connections[-1].label if connections else "",
        "address": connect_address(settings.PUBLIC_BASE_URL),
    }
    if _is_htmx(request):
        return render(request, "boards/welcome/_connected.html", context)
    return render(request, "boards/welcome/connect.html", context)


def _board_build(workspace_id: int, within: set[int]) -> BoardBuild | None:
    """What the AI has built so far (K189.2), from the reads its MCP tools
    give (list_boards, get_board_summary, list_agents, get_playbook,
    list_activity): the newest board the person opens, the one the AI just
    made."""
    boards = list_boards.execute(workspace_id, within=within)
    if not boards:
        return None
    board = max(boards, key=lambda b: b.pk)
    summary = get_board_summary.execute(workspace_id, board.pk)
    agents = list_agents.execute(workspace_id, board.pk, within={board.pk})
    playbook = get_playbook.execute(workspace_id, board_id=board.pk)
    return BoardBuild(
        board_id=board.pk,
        board_name=board.name,
        stages=tuple(column.name for column in summary.columns),
        helpers=tuple(agent.name for agent in agents),
        rules=playbook is not None,
        first_card=get_first_agent_card.execute(workspace_id, board.pk),
    )


@require_GET
# The page checks its own URL for the live list (204 while it is unchanged):
# a cache must not serve one answer for the other.
@vary_on_headers("HX-Request")
def welcome_talk_view(request: HttpRequest) -> HttpResponse:
    build = _board_build(current_workspace_id(request), reachable_board_ids(request))
    key = build_key(build)
    polled = _is_htmx(request)
    seen = request.GET.get("seen") if polled else None
    if polled and seen == key:
        return HttpResponse(status=204)
    app = _welcome_app(request)
    steps = build_steps(build, seen)
    context = {
        "step": 3,
        "steps": WELCOME_STEPS,
        "app": app,
        "start_message": start_message(),
        "build": build,
        "build_steps": steps,
        "news": announcement(steps),
        "complete": is_complete(build),
        "check_url": "?" + urlencode({"app": app.key if app else "", "seen": key}),
    }
    if polled:
        return render(request, "boards/welcome/_build.html", context)
    return render(request, "boards/welcome/talk.html", context)


@require_GET
def welcome_ready_view(request: HttpRequest) -> HttpResponse:
    """The end of the AI path (K189.2): the board the AI made, its stages
    and AI helpers, then Open my board."""
    workspace_id = current_workspace_id(request)
    board_id = parse_positive_id(request.GET.get("board", ""))
    if board_id is None:
        raise Http404("No board.")
    try:
        # The board comes in the query, which BoardReachMiddleware does not read.
        check_reach.board(current_viewer(request), board_id)
        summary = get_board_summary.execute(workspace_id, board_id)
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    context = {
        "summary": summary,
        "helpers": [
            agent.name
            for agent in list_agents.execute(workspace_id, summary.board_id, within={board_id})
        ],
    }
    return render(request, "boards/welcome/ready.html", context)


def _welcome_board_response(
    request: HttpRequest, name: str, area: str, errors: dict[str, str], status: int = 200
) -> HttpResponse:
    context = {
        "name": name,
        "area": area,
        "errors": errors,
        "areas": [(m, board_template(m.template).columns) for m in PROCESS_MODELS],
    }
    return render(request, "boards/welcome/board.html", context, status=status)


@require_http_methods(["GET", "POST"])
def welcome_board_view(request: HttpRequest) -> HttpResponse:
    if request.method == "GET":
        model = process_model(WELCOME_DEFAULT_AREA)
        return _welcome_board_response(request, model.board_name, model.key, {})
    form = WelcomeBoardForm(request.POST)
    name = request.POST.get("name", "")
    if not form.is_valid():
        return _welcome_board_response(
            request, name, "", {"area": str(form.errors["area"][0])}, 422
        )
    model = process_model(form.cleaned_data["area"])
    try:
        board = create_board.execute(
            current_workspace_id(request),
            BoardData(name=form.cleaned_data["name"], template=model.template),
            actor=current_actor(request),
        )
    except (InvalidBoardName, BoardNameAlreadyTaken) as exc:
        return _welcome_board_response(request, name, model.key, {"name": str(exc)}, 422)
    # Through _created, like "New board": the board opens as one just made.
    return _created(request, board.pk)


@require_http_methods(["GET", "POST"])
def new_board_view(request: HttpRequest) -> HttpResponse:
    """ "+ New board" (#12): a name, a template and the card key prefix
    (K68), through the same use case
    as the MCP `create_board` tool. A domain error comes back on its field
    with 422, the input kept; success opens the new board."""
    if request.method == "GET":
        return _new_board_response(request, {"template": PRESELECTED_TEMPLATE})
    form = BoardForm(request.POST)
    form.is_valid()  # Always valid: the rules are the use case's.
    name, template = form.cleaned_data["name"], form.cleaned_data["template"]
    key_prefix = form.cleaned_data["key_prefix"]
    visibility = _chosen_visibility(form.cleaned_data["visibility"])
    team_id = parse_positive_id(form.cleaned_data["team"])
    data = BoardData(
        name=name,
        template=template,
        key_prefix=key_prefix,
        visibility=visibility,
        team_id=team_id,
    )
    errors: dict[str, str] = {}
    try:
        board = create_board.execute(
            current_workspace_id(request), data, actor=current_actor(request)
        )
    except (InvalidBoardName, BoardNameAlreadyTaken) as exc:
        errors["name"] = str(exc)
    except InvalidKeyPrefix as exc:
        errors["key_prefix"] = str(exc)
    except UnknownBoardTemplate as exc:
        errors["template"] = str(exc)
    except (TeamRequired, TeamNotAvailable) as exc:
        errors["visibility"] = str(exc)
    if errors:
        context = {
            "name": name,
            "template": template,
            "key_prefix": key_prefix,
            "visibility": visibility.value,
            "team": team_id,
            "errors": errors,
        }
        return _new_board_response(request, context, status=422)
    return _created(request, board.pk)


@require_GET
@vary_on_headers("HX-Request")
def keep_running_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """The board menu's "Keep it running" (K148.3): the request a person
    sends their AI so it schedules the board's routine, with the real ids.
    With htmx, the board's links load it as a modal (K196); without, a page."""
    workspace_id = current_workspace_id(request)
    try:
        board = get_board.execute(workspace_id, board_id)
        keep = keep_it_running.execute(workspace_id, board_id, person_id=current_actor(request).id)
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    template = (
        "boards/_keep_running_dialog.html" if _is_htmx(request) else "boards/keep_running.html"
    )
    context = {
        "board": board,
        "request_text": keep.text,
        "instruction": keep.instruction,
        "mine": keep.mine,
    }
    return render(request, template, context)


@require_GET
def rename_board_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """The old "Rename board" address (#12): the name lives on the board's
    settings, General (K157.1, K409.1)."""
    return redirect("boards:settings_general", board_id=board_id, permanent=True)


@require_GET
def board_settings_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """The board's settings section (K409.1): its index, the section's home
    on a phone, lists General, Access, Card fields, Agents (K409.2),
    Playbook (K409.3) and Integrations (K418) with what each holds. Reads
    only (get_board, list_board_fields, list_agents, get_playbook,
    list_integrations), as the MCP tools do."""
    workspace_id = current_workspace_id(request)
    board = _board_or_404(workspace_id, board_id)
    context = {
        "board": board,
        "fields": list_board_fields.execute(workspace_id, board_id),
        "agents": list_agents.execute(workspace_id, board_id, within={board_id}),
        "playbook": get_playbook.execute(workspace_id, board_id=board_id),
        "keep_running": get_playbook.execute(
            workspace_id, board_id=board_id, document=Document.KEEP_RUNNING
        ),
        "integrations": list_integrations.execute(workspace_id, board_id, within={board_id}),
    }
    return render(request, "boards/settings.html", context)


@require_http_methods(["GET", "POST"])
def board_general_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """Settings, General (K157.1, K409.1): the board's name, renamed through
    the same use case as the MCP `update_board` tool (a taken or blank name
    comes back inline with 422), its watch URL and Archive."""
    workspace_id = current_workspace_id(request)
    board = _board_or_404(workspace_id, board_id)
    if request.method == "GET":
        return _general_page(request, board, board.name)
    form = BoardForm(request.POST)
    form.is_valid()  # Always valid: the rules are the use case's.
    name = form.cleaned_data["name"]
    try:
        renamed = update_board.execute(workspace_id, board_id, name, actor=current_actor(request))
    except (InvalidBoardName, BoardNameAlreadyTaken) as exc:
        return _general_page(request, board, name, error=str(exc), status=422)
    messages.success(request, f"Board renamed to “{renamed.name}”.")
    return redirect("boards:settings_general", board_id=board_id)


def _general_page(
    request: HttpRequest, board: "Board", name: str, *, error: str = "", status: int = 200
) -> HttpResponse:
    workspace_id = current_workspace_id(request)
    context = {
        "board": board,
        "section": "general",
        "name": name,
        "error": error,
        # What stops on archive, counted in its confirmation (K157.5).
        "agents": list_agents.execute(workspace_id, board.pk, within={board.pk}),
        "integrations": len(list_integrations.execute(workspace_id, board.pk, within={board.pk})),
        # Every board of the workspace: "keeps one active board" is the
        # workspace's rule (update_board checks it the same way), and the
        # page only shows whether the button is enabled.
        "archivable": is_archivable(
            [b.pk for b in list_boards.execute(workspace_id, within=None)], board.pk
        ),
        # An archived board's URL answers 404 and takes no rotation (K284.2).
        "watch_url": None if board.archived_at else _watch_url(workspace_id, board.pk),
    }
    return render(request, "boards/settings_general.html", context, status=status)


def _watch_url(workspace_id: int, board_id: int) -> str:
    """The board's public version URL (K284), the same one the MCP
    get_board_version returns as `watch_url`."""
    key = get_watch_key.execute(workspace_id, board_id)
    return settings.PUBLIC_BASE_URL + reverse("tasks:watch_version", args=[board_id, key])


@require_POST
def rotate_watch_url_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """Board settings' "Generate new" for the watch URL, once confirmed in
    its dialog (K284.2), through the same use case as the MCP
    update_board(rotate_watch_url=true). The old URL answers 404 from now on."""
    try:
        update_board.execute(
            current_workspace_id(request),
            board_id,
            rotate_watch_url=True,
            actor=current_actor(request),
        )
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    except BoardArchived as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "New watch URL generated. The old one no longer works.")
    return redirect(reverse("boards:settings_general", args=[board_id]) + "#watch-url")


def _field_input(field: FieldSpec) -> FieldInput:
    return FieldInput(
        name=field.name,
        type=field.type,
        key=field.key,
        options=field.options,
        on_card=field.on_card,
    )


def _settings_fields(request: HttpRequest, board_id: int) -> tuple[FieldSpec, ...]:
    try:
        return list_board_fields.execute(current_workspace_id(request), board_id)
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc


def _set_fields(
    request: HttpRequest,
    board_id: int,
    fields: list[FieldInput],
    *,
    drop_old_values: bool = False,
) -> None:
    set_board_fields.execute(
        current_workspace_id(request),
        board_id,
        fields,
        drop_old_values=drop_old_values,
        actor=current_actor(request),
    )


def _card_fields_section(board_id: int) -> HttpResponse:
    return redirect("boards:card_fields", board_id=board_id)


def _card_fields_page(
    request: HttpRequest,
    board_id: int,
    fields: tuple[FieldSpec, ...],
    *,
    new_field: CardFieldForm | None = None,
    field_error: str = "",
    confirm_drop: bool = False,
    status: int = 200,
) -> HttpResponse:
    context = {
        "board": _board_or_404(current_workspace_id(request), board_id),
        "section": "fields",
        "fields": fields,
        "on_card_count": sum(field.on_card for field in fields),
        "max_on_card": MAX_ON_CARD,
        "field_types": TYPE_LABELS.items(),
        "new_field": new_field.data if new_field else {},
        "field_error": field_error,
        "confirm_drop": confirm_drop,
    }
    return render(request, "boards/card_fields.html", context, status=status)


@require_http_methods(["GET", "POST"])
def card_fields_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """Settings, Card fields (K257.1, K409.1): the board's fields and "New
    field", which sends the board's list plus the new field through
    set_board_fields, the use case behind the MCP update_board(fields=[...]).
    A refused field comes back in the open form (422) with what was typed;
    a removed field sent back as another type comes back asking to drop
    its old values (K444), and the confirmation posts it again with
    drop_old_values."""
    current = _settings_fields(request, board_id)
    if request.method == "GET":
        return _card_fields_page(request, board_id, current)
    form = CardFieldForm(request.POST)
    form.is_valid()  # Always valid: the rules are the domain's.
    data = form.cleaned_data
    added = FieldInput(name=data["name"], type=data["type"], options=data["options"])
    try:
        _set_fields(
            request,
            board_id,
            [*map(_field_input, current), added],
            drop_old_values=data["drop_old_values"],
        )
    except BoardError as exc:
        return _card_fields_page(
            request,
            board_id,
            current,
            new_field=form,
            field_error=str(exc),
            confirm_drop=isinstance(exc, RemovedFieldRetyped),
            status=422,
        )
    return _card_fields_section(board_id)


_FIELD_EDITS = {
    "up": lambda fields, key: with_field_moved(fields, key, -1),
    "down": lambda fields, key: with_field_moved(fields, key, 1),
    "on_card": lambda fields, key: with_field_on_card(fields, key, on_card=True),
    "off_card": lambda fields, key: with_field_on_card(fields, key, on_card=False),
    "remove": without_field,
}


@require_POST
def edit_card_field_view(request: HttpRequest, board_id: int, key: str) -> HttpResponse:
    """One edit of a field on Board settings (K257.1): move it, put it on or
    off the card, or remove it (archived with its values). The whole list
    goes through set_board_fields, as the MCP update_board(fields=[...])
    does; a refusal (a fourth field on the card) is a message."""
    current = _settings_fields(request, board_id)
    if key not in {field.key for field in current}:
        raise Http404("No such field on this board.")
    form = CardFieldEditForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Unknown field action.")
    edited = _FIELD_EDITS[form.cleaned_data["action"]](current, key)
    try:
        _set_fields(request, board_id, [_field_input(field) for field in edited])
    except BoardError as exc:
        messages.error(request, str(exc))
    return _card_fields_section(board_id)


@require_POST
def archive_board_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """Board settings' "Archive board", once confirmed in its dialog (K157.5),
    through the same use case as the MCP `update_board` tool (archived).
    The person goes on to the next active board, which shows "Archived
    <name>. Undo" once; the last active board stays, with the refusal."""
    workspace_id = current_workspace_id(request)
    # The "Boards" area's Archive (K403) goes back to the area.
    from_area = request.POST.get("from") == "manage"
    # Where the person goes next: a board they open (K395.4).
    active = [b.pk for b in list_boards.execute(workspace_id, within=reachable_board_ids(request))]
    try:
        board = update_board.execute(
            workspace_id, board_id, archived=True, actor=current_actor(request)
        )
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    except LastActiveBoard as exc:
        messages.error(request, str(exc))
        if from_area:
            return redirect("boards:manage")
        return redirect("boards:settings_general", board_id=board_id)
    if from_area:
        messages.success(request, f"Archived {board.name}. Restore it from Archived.")
        return redirect("boards:manage")
    request.session[BOARD_TOAST_SESSION_KEY] = {
        "text": f"Archived {board.name}.",
        "undo_board_id": board_id,
    }
    following = board_after(active, board_id)
    if following is None:
        return redirect("core:my_boards")
    return redirect(_board_page(workspace_id, following))


@require_POST
def unarchive_board_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """The archive toast's Undo, or Restore on an archived board's settings
    (K157.5), through the same use case as the MCP `update_board` tool
    (archived: false). Back to the board, which says it is restored; from
    the "Boards" area's Archived tab (K403.2), back to that tab."""
    from_area = request.POST.get("from") == "manage"
    try:
        board = update_board.execute(
            current_workspace_id(request),
            board_id,
            archived=False,
            actor=current_actor(request),
        )
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    if from_area:
        messages.success(request, f"Restored {board.name}. It is back in Active.")
        return redirect(_archived_tab())
    request.session[BOARD_TOAST_SESSION_KEY] = {
        "text": f"Restored {board.name}.",
        "undo_board_id": None,
        "restored": True,
    }
    return redirect(board_path(board_id, board.name))


def _column_or_404(request: HttpRequest, column_id: int) -> "Column":
    try:
        return get_column.execute(current_workspace_id(request), column_id)
    except ColumnNotFound as exc:
        raise Http404(str(exc)) from exc


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


# The column views below share one shape: call the use case, flash its
# outcome (a domain error, or what changed) and go back to the board. The
# board's column controls post them with htmx and swap #board-content from
# the redirected page (boards/columns.js), so the flash shows and is
# announced without a full reload; without JS the same POST reloads. They
# post to their URL plus the board's view query (K82), so the way back keeps
# the view: Hide subtasks, the label filter and the field filter (K276.2).


def _back_to_board(request: HttpRequest, board_id: int) -> HttpResponse:
    """The board with the view this request sent (parse_board_view), every
    parameter of it; the board page canonicalizes it on the GET that follows."""
    board = _board_page(current_workspace_id(request), board_id)
    return redirect(board + parse_board_view(request).query())


@require_POST
def add_column_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """'+ Column' (#13), through the same use case as the MCP `add_column`."""
    form = ColumnNameForm(request.POST)
    form.is_valid()  # Always valid: the name rules are the use case's.
    try:
        column = add_column.execute(
            current_workspace_id(request),
            board_id,
            form.cleaned_data["name"],
            actor=current_actor(request),
        )
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    except BoardError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Column “{column.name}” added.")
    return _back_to_board(request, board_id)


@require_POST
def rename_column_view(request: HttpRequest, column_id: int) -> HttpResponse:
    """The column menu's rename (#13), as the MCP `rename_column`."""
    column = _column_or_404(request, column_id)
    form = ColumnNameForm(request.POST)
    form.is_valid()  # Always valid: the name rules are the use case's.
    try:
        renamed = rename_column.execute(
            current_workspace_id(request),
            column_id,
            form.cleaned_data["name"],
            actor=current_actor(request),
        )
    except BoardError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Column renamed to “{renamed.name}”.")
    return _back_to_board(request, column.board_id)


def _removed_message(request: HttpRequest, column: "Column", removed: RemovedColumn) -> str:
    message = f"Column “{column.name}” removed"
    if removed.target_column_id is None or not removed.moved_task_ids:
        return message + "."
    target = get_column.execute(current_workspace_id(request), removed.target_column_id)
    moved = _plural(len(removed.moved_task_ids), "task")
    return f"{message}; {moved} moved to “{target.name}”."


@require_POST
def remove_column_view(request: HttpRequest, column_id: int) -> HttpResponse:
    """The column menu's remove (#13), as the MCP `remove_column`: a column
    with tasks names where they go; the person is the actor of their
    "moved" timeline entries."""
    column = _column_or_404(request, column_id)
    form = RemoveColumnForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Choose a column to move the tasks to.")
    try:
        removed = remove_column.execute(
            current_workspace_id(request),
            column_id,
            form.cleaned_data["target_column_id"],
            actor=current_actor(request),
        )
    except BoardError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, _removed_message(request, column, removed))
    return _back_to_board(request, column.board_id)


@require_POST
def reorder_columns_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """The column drag and the "Move left/right" buttons (#13): both post
    the whole order, as the MCP `reorder_columns`, so a double submit lands
    in the same order."""
    form = ColumnOrderForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Give the column ids, comma-separated.")
    try:
        reorder_columns.execute(
            current_workspace_id(request),
            board_id,
            form.cleaned_data["column_ids"],
            actor=current_actor(request),
        )
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    except BoardError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Columns reordered.")
    return _back_to_board(request, board_id)


@require_GET
def archived_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """The board's "Archived" list (#20, v6 #ar): its archived tasks, newest
    first, each with Restore (tasks:unarchive, back here)."""
    workspace_id = current_workspace_id(request)
    try:
        board = get_board.execute(workspace_id, board_id)
        tasks = list_archived_tasks.execute(workspace_id, board_id)
    except BoardNotFound as exc:
        raise Http404(str(exc)) from exc
    return render(request, "boards/archived.html", {"board": board, "tasks": tasks})


# ---- a board's Access page (K395.6, UI-only: ADR-001, Board access) ---------


def _access_page(
    request: HttpRequest,
    board_id: int,
    context: dict[str, object] | None = None,
    status: int = 200,
    access: BoardAccess | None = None,
) -> HttpResponse:
    """Who opens the board, on the page and through MCP: its visibility and
    team, its members, who opens it through its team, the Owners who open
    it anyway, and, for its creator, its team's leaders or an Owner, the
    controls to change them. The middleware checked the board is in the
    person's reach."""
    workspace_id = current_workspace_id(request)
    board = _board_or_404(workspace_id, board_id)
    if access is None:
        access = get_board_access.execute(workspace_id, board_id, current_actor(request).id)
    page = {"board": board, "section": "access", "access": access, **(context or {})}
    return render(request, "boards/access.html", page, status=status)


@require_GET
def access_view(request: HttpRequest, board_id: int) -> HttpResponse:
    return _access_page(request, board_id)


@require_GET
def old_access_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """The Access page's address before the settings section (K409.1)."""
    return redirect("boards:access", board_id=board_id, permanent=True)


def _access_refused(request: HttpRequest, board_id: int, exc: BoardError) -> HttpResponse:
    """A refused change: 403 for someone who may not manage the board, 422
    for a rule (the last member of a private board, a person from outside,
    a team board with no team or a team the person may not give it)."""
    status = 403 if isinstance(exc, AccessChangeNotAllowed) else 422
    return _access_page(request, board_id, {"error": str(exc)}, status=status)


def _access_saved(board_id: int, text: str, request: HttpRequest) -> HttpResponse:
    messages.success(request, text)
    return redirect("boards:access", board_id=board_id)


@require_POST
def access_visibility_view(request: HttpRequest, board_id: int) -> HttpResponse:
    """ "Who can open it" and the board's team (K398.4). A change that people
    would stop opening asks first: the page lists them, and Confirm posts
    again."""
    form = VisibilityForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Choose workspace, team or private.")
    visibility = BoardVisibility(form.cleaned_data["visibility"])
    team_id = form.cleaned_data["team"]
    workspace_id = current_workspace_id(request)
    actor = current_actor(request)
    try:
        team_id = team_for(visibility, team_id)
        if visibility is not BoardVisibility.WORKSPACE and not form.cleaned_data["confirm"]:
            to = (visibility, team_id)
            access = get_board_access.execute(workspace_id, board_id, actor.id, to=to)
            if access.can_manage and access.losing:
                return _access_page(request, board_id, {"confirm": to}, access=access)
        set_board_visibility.execute(
            workspace_id, board_id, visibility, team_id=team_id, actor=actor
        )
    except (AccessChangeNotAllowed, LastPrivateMember, TeamRequired, TeamNotAvailable) as exc:
        return _access_refused(request, board_id, exc)
    return _access_saved(board_id, _SAVED[visibility], request)


_SAVED = {
    BoardVisibility.WORKSPACE: "Everyone in the workspace can open it now.",
    BoardVisibility.TEAM: "Its team, the people added and the Owners can open it now.",
    BoardVisibility.PRIVATE: "Only its members, its team's leaders and Owners can open it now.",
}


@require_POST
def access_add_member_view(request: HttpRequest, board_id: int) -> HttpResponse:
    form = BoardMemberForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Choose a person.")
    try:
        add_board_member.execute(
            current_workspace_id(request),
            board_id,
            form.cleaned_data["person_id"],
            actor=current_actor(request),
        )
    except (AccessChangeNotAllowed, NotAWorkspacePerson) as exc:
        return _access_refused(request, board_id, exc)
    return _access_saved(board_id, "Added to the board.", request)


@require_POST
def access_remove_member_view(request: HttpRequest, board_id: int, person_id: int) -> HttpResponse:
    try:
        remove_board_member.execute(
            current_workspace_id(request), board_id, person_id, actor=current_actor(request)
        )
    except (AccessChangeNotAllowed, LastPrivateMember) as exc:
        return _access_refused(request, board_id, exc)
    return _access_saved(board_id, "Removed from the board.", request)
