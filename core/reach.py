"""What a page may name (K395.4): every id in the URL of a signed-in
request is checked against the boards the person opens before the view
runs. The page's counterpart of apps/mcp/reach.py, with the same checks
(apps/agents/usecases/check_reach.py) for a Viewer built from the
signed-in person.

One table, by argument name, instead of a check in each view: a route
added later with a known id argument is covered without a line of its
own, and core/test_reach fails on any id argument this table does not
classify. An id out of reach is answered 404 exactly like an id that does
not exist: the check raises the same error for both, before the view.

BoardReachMiddleware (core/middleware.py) runs it: secure by default, as
the sign-in is (LoginRequiredMiddleware). A page with no sign-in has no
person to check and is skipped; each such route that takes a checked id
is listed in PUBLIC with what guards it instead.

An id a form posts is not read here: the page answers a missing one its
own way (a 422 with "Column not found."), and an out-of-reach one must
read the same. FORM_FIELDS says, for each id field, what refuses one on
a board out of reach with the missing id's error.
"""

from collections.abc import Callable, Iterable
from typing import Any

from django.http import Http404, HttpRequest

from apps.agents.domain.exceptions import AgentError
from apps.agents.usecases import check_reach
from apps.boards.domain.access import Viewer
from apps.boards.domain.exceptions import BoardError
from apps.integrations.domain.exceptions import IntegrationError
from apps.tasks.domain.exceptions import TaskError
from core.workspace import current_viewer

# Any: the value as the route's converter gives it (an int, or the
# attachment's UUID).
CHECKED: dict[str, Callable[[Viewer, Any], None]] = {
    "board_id": check_reach.board,
    "column_id": check_reach.column,
    "task_id": check_reach.task,
    "agent_id": check_reach.agent,
    "integration_id": check_reach.integration,
    "request_id": check_reach.approval_request,
    "attachment_id": check_reach.attachment,
    "tag_id": check_reach.tag,
}

# URL id arguments that need no check of their own, and why.
UNCHECKED: dict[str, str] = {
    "person_id": "people are of the workspace, not of a board (the members page)",
    "invitation_id": "invitations are to the workspace, not to a board",
    "team_id": (
        "teams are of the workspace, not of a board (the Teams page): its use cases look the"
        " team up in the person's workspace (TeamNotFound, 404); the page lists only the boards"
        " of a team the person opens"
    ),
    "token_id": "workspace tokens and OAuth connections are the workspace's (Connect AI)",
    "image_id": "an agent's avatar, public by its unguessable UUID (K219.2)",
    "public_id": "an integration's public hook or form, guarded by its secret id (ADR-002)",
}

# Routes without sign-in that take a checked id, and what guards them.
PUBLIC: dict[str, str] = {
    "tasks:attachment": "a session or an MCP token (K85.2): the view checks the file for either (K395.5)",
    "tasks:watch_version": "the board's secret watch key (K104), not a person",
}

# Id fields of forms, and what refuses one on a board out of reach with
# the error of a missing one.
FORM_FIELDS: dict[str, str] = {
    "board": (
        "the Reports page's board, By column (K407.2), a GET query: get_work_report takes only"
        " a board of the reader's report scope (BoardNotFound, 404)"
    ),
    "column_id": (
        "a move: the task's board (move_task); an integration's rules, email rules or form:"
        " the integration's board; a new integration: the view checks it (ColumnNotFound)"
    ),
    "target_column_id": "where a removed column's cards go: the column's board (remove_column)",
    "column_ids": "a new column order: the board's columns (reorder_columns)",
    "close_column_id": "an integration's close column: the integration's board (update_rules)",
    "parent_id": "a card's parent: the view checks it (ParentNotFound)",
    "depends_on": "a card's dependencies: the view checks them (DependencyNotFound)",
    "assignee_agent_id": "an integration's assignee: the view checks it (AgentNotFound)",
    "manager_agent_id": "the workspace webhook's manager: the view checks it (InvalidManagerAgent)",
    "delivery_id": "a delivery of the integration in the URL, itself checked (allow_sender)",
    "assignee": (
        'a card\'s assignee, "person:<id>" or "agent:<id>": the view checks an agent'
        " (AssigneeNotInWorkspace); a person without access is AssigneeHasNoAccess"
    ),
    "invitation": "an invitation to the workspace, not to a board",
    "team": (
        "a board's team on its Access page: teams are the workspace's, and set_board_visibility"
        " takes only one of the person's workspace they may give it (TeamNotAvailable)"
    ),
    "person_id": (
        "a person to add to the board in the URL, itself checked: people are of the"
        " workspace, and add_board_member refuses anyone else (NotAWorkspacePerson); or to a"
        " team, whose add_team_member refuses anyone else (MemberNotFound)"
    ),
}

# Every other field of a form: it names nothing on a board (text, flags,
# choices, numbers that are positions, versions or timeline cursors).
# core/test_reach fails on a field in neither list, whatever its name.
FORM_PLAIN_FIELDS = frozenset(
    {
        *("action", "add_field", "add_kind", "allowed_senders", "area", "attached"),
        *("base_version", "before", "browser", "checked", "choices", "choose", "color"),
        "confirm",
        "drop_old_values",
        *("content", "current_password", "days", "description", "description_template"),
        *("email", "emails"),
        *("enabled", "group_by_template", "image", "is_trigger", "item", "item_text"),
        *("keep_attachments", "key", "key_prefix", "kind", "label", "leader", "name"),
        "new_email",
        *("new_password1", "new_password2", "old_password", "on_grouped_done", "options"),
        *("password", "photo", "position", "preset", "q", "remove", "remove_image"),
        *("replies", "role", "sample", "secret", "seen", "since", "sound", "subtasks", "tab"),
        *("template", "text", "title", "title_template", "type", "until", "v", "value"),
        *("verification", "view", "visibility", "webhook_authorization", "webhook_url", "who"),
    }
)

_ERRORS = (AgentError, BoardError, IntegrationError, TaskError)


def check_url(viewer: Viewer, url_kwargs: dict[str, Any]) -> None:
    """Raise Http404 on the first URL argument naming something that does
    not exist or is on a board out of the viewer's reach."""
    try:
        for name in CHECKED.keys() & url_kwargs.keys():
            CHECKED[name](viewer, url_kwargs[name])
    except _ERRORS as exc:
        raise Http404 from exc


def names_anything(url_kwargs: dict[str, Any]) -> bool:
    """Whether a URL names an id to check: only then is the viewer's
    workspace looked up."""
    return bool(CHECKED.keys() & url_kwargs.keys())


def check_form_ids(
    request: HttpRequest,
    check: Callable[[Viewer, int], None],
    ids: int | Iterable[int] | None,
    missing: Callable[[int], Exception],
) -> None:
    """Raise `missing(id)`, the error the page shows for an id that does
    not exist, on the first id a form posts that names something on a
    board out of the signed-in person's reach (FORM_FIELDS). For the fields
    whose use case tells "another board" from "missing": without this, the
    page would tell a private board's id exists."""
    if ids is None:
        return
    viewer = current_viewer(request)
    for one in [ids] if isinstance(ids, int) else ids:
        try:
            check(viewer, one)
        except _ERRORS as exc:
            raise missing(one) from exc
