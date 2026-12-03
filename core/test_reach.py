"""K395.4: the leak suite of the pages. A member of the workspace who is
not on a private board never reads nor writes it through any page: every
route that names a board, column, task, agent, integration, approval
request, attachment or tag of that board answers 404, as for an id that
does not exist, and no list shows it.

Driven over HTTP with the URLconf as it is: every route is walked, so a
route added later with a known id argument is tested without a line of its
own, and one with an id argument nobody classified fails here until
someone says how it is kept from leaking. The same goes for the id fields
of the forms. Everything on the private board carries the marker "ZQX~";
no page the member gets may contain it.
"""

import importlib
import json
import pkgutil
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from django import forms
from django.contrib.auth.models import User
from django.test import Client, RequestFactory
from django.urls import URLPattern, URLResolver, get_resolver, reverse

import apps
from apps.accounts.domain.notifications import NotificationPreferences
from apps.accounts.usecases import set_notification_preferences
from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.usecases import check_reach, issue_workspace_token, list_agents
from apps.boards._reach_helpers import HIDDEN, hidden_board, led_and_shared
from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import list_columns
from apps.dispatches.usecases import get_workspace_webhook
from apps.integrations.factories import IntegrationFactory
from apps.integrations.usecases import get_integration, list_integrations
from apps.tasks._attachment_helpers import attach
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import (
    add_comment,
    create_tag,
    get_task,
    list_my_mentions,
    move_task,
    request_approval,
)
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    WorkspaceFactory,
)
from apps.workspaces.usecases import remove_member
from core.reach import (
    CHECKED,
    FORM_FIELDS,
    FORM_PLAIN_FIELDS,
    PUBLIC,
    UNCHECKED,
    check_form_ids,
)

# "~" is in no token alphabet (CSRF, session, base64url): a random token
# on a page can never spell the marker.
MARKER = "ZQX~"
HTMX = {"HX-Request": "true"}
# A kwarg or a form field that names something: `*_id`, `*_ids`, and the
# task ids a dependency form sends.
ID_NAME = re.compile(r"(_ids?|^depends_on)$")
# Namespaces that are not the product's pages: the Django admin (staff
# only, every board by design) and the OAuth endpoints (no board id).
SKIPPED_NAMESPACES = {"admin", "oauth2_provider"}


@dataclass(frozen=True)
class Route:
    name: str
    kwargs: tuple[str, ...]
    callback: Callable[..., Any]

    @property
    def public(self) -> bool:
        return getattr(self.callback, "login_required", True) is False


def _walk(
    patterns: list[URLPattern | URLResolver], namespace: str = "", kwargs: tuple[str, ...] = ()
) -> Iterator[Route]:
    for pattern in patterns:
        names = kwargs + tuple(pattern.pattern.regex.groupindex)
        if isinstance(pattern, URLResolver):
            if pattern.namespace in SKIPPED_NAMESPACES:
                continue
            inner = f"{namespace}{pattern.namespace}:" if pattern.namespace else namespace
            yield from _walk(pattern.url_patterns, inner, names)
        elif pattern.name is not None:
            yield Route(f"{namespace}{pattern.name}", names, pattern.callback)


ROUTES = sorted(_walk(get_resolver().url_patterns), key=lambda route: route.name)
CHECKED_ROUTES = [
    route for route in ROUTES if not route.public and set(route.kwargs) & set(CHECKED)
]


def _forms() -> Iterator[type[forms.BaseForm]]:
    for module in pkgutil.iter_modules(apps.__path__):
        try:
            importlib.import_module(f"apps.{module.name}.forms")
        except ModuleNotFoundError:
            continue
    importlib.import_module("core.forms")
    pending: list[type[forms.BaseForm]] = [forms.BaseForm]
    while pending:
        form = pending.pop()
        pending.extend(form.__subclasses__())
        if form.__module__.startswith(("apps.", "core.")):
            yield form


@dataclass(frozen=True)
class World:
    """A workspace with a hidden board holding one of everything a page
    can name, all marked, an archived hidden board, an open board, an
    owner, an insider who opens the hidden boards and a member who does
    not. The fixture builds one world per way of hiding a board (K398.2,
    apps/boards/_reach_helpers.py): private, a Team board of another team,
    a Private board of the member's own team, and a Private board of
    another team whose leader the member is not."""

    workspace_id: int
    owner: User
    insider: User
    member: User
    ids: dict[str, Any]
    open_board: int
    open_column: int
    open_task: int
    open_agent: int
    open_integration: int


@pytest.fixture(params=HIDDEN)
def world(request: pytest.FixtureRequest, db: None) -> World:
    workspace = WorkspaceFactory.create()
    owner = MembershipFactory.create(workspace=workspace, role=Role.OWNER).user
    insider = MembershipFactory.create(workspace=workspace, role=Role.MEMBER).user
    member = MembershipFactory.create(workspace=workspace, role=Role.MEMBER).user
    people = {"outsider": member.pk, "insider": insider.pk}
    secret = hidden_board(request.param, workspace.id, name=f"Secret {MARKER}", **people)
    hidden_board(
        request.param,
        workspace.id,
        name=f"Shelved {MARKER}",
        archived_at=datetime(2026, 1, 1, tzinfo=UTC),
        **people,
    )
    column = ColumnFactory.create(board_id=secret, name=f"Col {MARKER}")
    task = TaskFactory.create(column=column, title=f"Task {MARKER}")
    agent = AgentFactory.create(board_id=secret, name=f"Agent {MARKER}")
    integration = IntegrationFactory.create(column=column, name=f"Hook {MARKER}")
    pending = request_approval.execute(
        Actor.agent(agent.id), workspace.id, task.id, f"Open {MARKER}?", None, "e1"
    )
    # A mention written while the member still opened the board (K412: a
    # new one to someone who does not is refused); it stays in the text.
    board_access_gateway.add_member(secret, member.pk)
    add_comment.execute(
        workspace.id,
        task.id,
        f"@[Them](person:{member.pk}) look {MARKER}",
        actor=Actor.person(owner.pk),
    )
    board_access_gateway.remove_member(secret, member.pk)
    tag = create_tag.execute(
        workspace.id, secret, f"Tag {MARKER}", "red", actor=Actor.agent(agent.id)
    )
    attachment = attach(task, name=f"{MARKER}.png")
    open_board = BoardFactory.create(workspace=workspace, name="Open")
    open_column = ColumnFactory.create(board=open_board)
    return World(
        workspace_id=workspace.id,
        owner=owner,
        insider=insider,
        member=member,
        ids={
            "board_id": secret,
            "column_id": column.id,
            "task_id": task.id,
            "agent_id": agent.id,
            "integration_id": integration.id,
            "request_id": pending.pk,
            "attachment_id": attachment.id,
            "tag_id": tag.id,
        },
        open_board=open_board.id,
        open_column=open_column.id,
        open_task=TaskFactory.create(column=open_column, title="Open task").id,
        open_agent=AgentFactory.create(board=open_board, name="Open agent").id,
        open_integration=IntegrationFactory.create(column=open_column, name="Open hook").id,
    )


def _signed_in(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


# The other arguments a route takes, any valid value: the id decides.
FILLERS: dict[str, object] = {
    "key": "field",
    "filename": "file.png",
    "version": 1,
    "watch_key": "key",
    "rest": "rest",
    "person_id": 1,
}


def _url(route: Route, ids: dict[str, Any]) -> str:
    kwargs = {name: ids[name] if name in ids else FILLERS[name] for name in route.kwargs}
    return reverse(route.name, kwargs=kwargs)


@pytest.mark.unit
def test_every_id_argument_of_a_route_is_classified() -> None:
    unclassified = {
        f"{route.name}: {name}"
        for route in ROUTES
        for name in route.kwargs
        if ID_NAME.search(name) and name not in CHECKED and name not in UNCHECKED
    }
    assert unclassified == set(), "Add each to core/reach.py CHECKED, or UNCHECKED with why."


@pytest.mark.unit
def test_every_public_route_naming_a_board_says_why() -> None:
    """A page without sign-in has no person to check: each such route that
    takes a checked id says what guards it instead."""
    public = {route.name for route in ROUTES if route.public and set(route.kwargs) & set(CHECKED)}
    assert public == set(PUBLIC)


@pytest.mark.unit
def test_every_field_of_a_form_is_classified() -> None:
    """Every field, not only those named like an id: "assignee" carries
    "agent:<id>" (K395.4 review). A new field fails here until it is in
    FORM_FIELDS (it names something) or FORM_PLAIN_FIELDS (it does not)."""
    unclassified = {
        f"{form.__module__}.{form.__name__}: {name}"
        for form in _forms()
        for name in getattr(form, "base_fields", {})
        if name not in FORM_FIELDS and name not in FORM_PLAIN_FIELDS
    }
    assert unclassified == set(), (
        "Add each to core/reach.py FORM_FIELDS with what refuses it, or FORM_PLAIN_FIELDS."
    )


@pytest.mark.unit
def test_no_field_is_both_an_id_and_plain() -> None:
    assert set(FORM_FIELDS) & FORM_PLAIN_FIELDS == set()


@pytest.mark.unit
def test_the_suite_walks_the_routes_that_name_a_board() -> None:
    # Guards the walk itself: a broken walk would make every test below pass.
    names = {route.name for route in CHECKED_ROUTES}
    assert {"boards:board", "boards:task", "tasks:detail", "agents:edit"} <= names


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.parametrize("route", CHECKED_ROUTES, ids=lambda route: route.name)
@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("headers", [{}, HTMX], ids=["page", "htmx"])
def test_a_private_id_is_not_found(
    world: World, route: Route, method: str, headers: dict[str, str]
) -> None:
    response = getattr(_signed_in(world.member), method)(_url(route, world.ids), headers=headers)

    assert response.status_code == 404
    assert MARKER not in response.content.decode(errors="replace")


MISSING = 999_999

# Posts that name, in a form field, something on the private board: one
# case at least per id field of FORM_FIELDS. Each builds (route, its URL
# arguments, the form) from the world and the id to send.
FormCase = Callable[[World, int], tuple[str, dict[str, int], dict[str, Any]]]
FORM_CASES: dict[str, list[FormCase]] = {
    "column_id": [
        lambda w, x: ("tasks:column", {"task_id": w.open_task}, {"column_id": x}),
        lambda w, x: ("tasks:move", {"task_id": w.open_task}, {"column_id": x, "position": 0}),
        lambda w, x: (
            "integrations:rules",
            {"integration_id": w.open_integration},
            {"column_id": x, "on_grouped_done": "reopen"},
        ),
        lambda w, x: (
            "integrations:board",
            {"board_id": w.open_board},
            {"kind": "tool", "preset": "generic_json", "name": "Mine", "column_id": x},
        ),
    ],
    "target_column_id": [
        lambda w, x: (
            "boards:remove_column",
            {"column_id": w.open_column},
            {"target_column_id": x},
        ),
    ],
    "column_ids": [
        lambda w, x: (
            "boards:reorder_columns",
            {"board_id": w.open_board},
            {"column_ids": [w.open_column, x]},
        ),
    ],
    "close_column_id": [
        lambda w, x: (
            "integrations:rules",
            {"integration_id": w.open_integration},
            {"column_id": w.open_column, "on_grouped_done": "reopen", "close_column_id": x},
        ),
    ],
    "parent_id": [lambda w, x: ("tasks:parent", {"task_id": w.open_task}, {"parent_id": x})],
    "depends_on": [
        lambda w, x: ("tasks:dependencies", {"task_id": w.open_task}, {"depends_on": [x]}),
    ],
    "assignee_agent_id": [
        lambda w, x: (
            "integrations:mapping",
            {"integration_id": w.open_integration},
            {"title_template": "{{ title }}", "assignee_agent_id": x},
        ),
    ],
    "assignee": [
        lambda w, x: ("tasks:assign", {"task_id": w.open_task}, {"assignee": f"agent:{x}"}),
        lambda w, x: ("tasks:unassign", {"task_id": w.open_task}, {"assignee": f"agent:{x}"}),
    ],
    "manager_agent_id": [
        lambda w, x: (
            "agents:workspace_webhook",
            {},
            {"webhook_url": "https://93.184.215.14/hook", "manager_agent_id": x},
        ),
    ],
}
# The private id each field names.
FORM_TARGETS = {
    "board_id": "board_id",
    "column_id": "column_id",
    "target_column_id": "column_id",
    "column_ids": "column_id",
    "close_column_id": "column_id",
    "parent_id": "task_id",
    "depends_on": "task_id",
    "assignee_agent_id": "agent_id",
    "assignee": "agent_id",
    "manager_agent_id": "agent_id",
}
# No case of their own: a delivery is scoped by the integration in the
# URL, which the middleware checks; an invitation, a person and a team
# (K398.4) are the workspace's. The Reports page's board (K407.2) is a GET
# query, not a post: test_reports_by_column_names_the_hidden_board_only_to_who_opens_it.
WITHOUT_A_CASE = {"board", "delivery_id", "invitation", "person_id", "team"}


@pytest.mark.unit
def test_every_id_field_of_a_form_has_a_case() -> None:
    assert set(FORM_FIELDS) - WITHOUT_A_CASE == set(FORM_CASES)


def _private_state(world: World) -> object:
    """What any of the posts could change on the private board or point at
    it from the open one."""
    workspace_id, secret = world.workspace_id, world.ids["board_id"]
    task = get_task.execute(workspace_id, world.open_task)
    hook = get_integration.execute(workspace_id, world.open_integration)
    return (
        [agent.pk for agent in list_agents.execute(workspace_id, secret, within=None)],
        [i.pk for i in list_integrations.execute(workspace_id, secret, within=None)],
        [c.pk for c in list_columns.execute(workspace_id, secret)],
        (task.column_id, task.parent, task.position, task.depends_on),
        (hook.column_id, hook.close_column_id, hook.assignee_agent_id),
        get_workspace_webhook.execute(workspace_id),
    )


def _strip(html: str) -> str:
    """The answer without what differs between two requests anyway: ids and
    the CSRF token."""
    return re.sub(r"\d+|csrfmiddlewaretoken\" value=\"[^\"]*\"", "", html)


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "case"),
    [(name, i) for name, cases in FORM_CASES.items() for i in range(len(cases))],
)
def test_a_private_id_in_a_form_reads_like_a_missing_one(
    world: World, name: str, case: int
) -> None:
    client = _signed_in(world.member)
    before = _private_state(world)

    def post(target: int) -> Any:
        route, kwargs, data = FORM_CASES[name][case](world, target)
        return client.post(reverse(route, kwargs=kwargs), data, headers=HTMX)

    refused = post(world.ids[FORM_TARGETS[name]])
    missing = post(MISSING)

    body = refused.content.decode()
    assert MARKER not in body
    assert (refused.status_code, _strip(body)) == (
        missing.status_code,
        _strip(missing.content.decode()),
    )
    assert _private_state(world) == before


def _page(client: Client, url: str) -> str:
    response = client.get(url, follow=True)
    assert response.status_code == 200, url
    return response.content.decode()


def _lists(world: World) -> list[str]:
    """Every page that lists boards, cards, agents or mentions across the
    workspace."""
    return [
        reverse("core:home"),
        reverse("core:my_boards"),
        reverse("boards:archived_boards"),
        # K403.1: the "Boards" area, both tabs, searched and filtered by
        # the hidden board's name, visibility and team.
        reverse("boards:manage"),
        reverse("boards:manage") + "?tab=archived",
        reverse("boards:manage") + "?q=Secret&visibility=private",
        reverse("boards:manage") + "?visibility=team",
        reverse("boards:board", kwargs={"board_id": world.open_board}),
        reverse("boards:task", kwargs={"board_id": world.open_board, "task_id": world.open_task}),
        reverse("tasks:detail", kwargs={"task_id": world.open_task}),
        reverse("boards:switcher_options", kwargs={"board_id": world.open_board}) + "?q=",
        reverse("boards:switcher_options", kwargs={"board_id": world.open_board}) + "?q=Secret",
        reverse("agents:list"),
        reverse("agents:list") + f"?board={world.ids['board_id']}",
        reverse("agents:list") + f"?edit={world.ids['agent_id']}",
        reverse("integrations:list"),
        reverse("playbooks:index"),
        reverse("playbooks:index") + f"?board={world.ids['board_id']}",
        reverse("playbooks:read", kwargs={"board_id": world.open_board}),
        reverse(
            "playbooks:role", kwargs={"board_id": world.open_board, "agent_id": world.open_agent}
        ),
        # K409.2: a board's Agents and an agent's page, in the board's settings.
        reverse("agents:board_agents", kwargs={"board_id": world.open_board}),
        reverse(
            "agents:agent", kwargs={"board_id": world.open_board, "agent_id": world.open_agent}
        ),
        # K418: a board's Integrations and an integration's page, in its settings.
        reverse("integrations:board", kwargs={"board_id": world.open_board}),
        reverse(
            "integrations:detail",
            kwargs={"board_id": world.open_board, "integration_id": world.open_integration},
        ),
        reverse("integrations:old_detail", kwargs={"integration_id": world.open_integration}),
        reverse("workspaces:teams"),
        # K410: every member reports, on the boards they open.
        reverse("tasks:reports") + "?view=people&days=90",
        reverse("tasks:reports") + "?view=boards&days=90",
        reverse("tasks:reports") + "?view=columns&days=90",
    ]


@pytest.mark.integration
@pytest.mark.django_db
def test_no_list_shows_the_private_board_to_a_member(world: World) -> None:
    client = _signed_in(world.member)
    responses = {url: client.get(url, follow=True) for url in _lists(world)}

    leaks = [
        url
        for url, response in responses.items()
        if response.status_code != 200 or MARKER in response.content.decode()
    ]

    assert leaks == []


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.parametrize("who", ["owner", "insider"])
def test_the_owner_and_the_insider_see_the_hidden_board(world: World, who: str) -> None:
    """The other direction (K398.2): the rule that hides the board from the
    member lets the insider in (board member, team member or leader)."""
    client = _signed_in(getattr(world, who))
    board = reverse("boards:board", kwargs={"board_id": world.ids["board_id"]})
    card = reverse("tasks:detail", kwargs={"task_id": world.ids["task_id"]})

    assert MARKER in _page(client, board)
    assert MARKER in _page(client, card)
    assert MARKER in _page(client, reverse("core:my_boards"))
    assert MARKER in _page(client, reverse("boards:manage"))


@pytest.mark.integration
@pytest.mark.django_db
def test_a_member_off_the_board_gets_not_found(world: World) -> None:
    client = _signed_in(world.member)
    board = reverse("boards:board", kwargs={"board_id": world.ids["board_id"]})
    card = reverse("tasks:detail", kwargs={"task_id": world.ids["task_id"]})

    assert client.get(board).status_code == 404
    assert client.get(card).status_code == 404
    assert MARKER not in _page(client, reverse("core:my_boards"))


@pytest.mark.integration
@pytest.mark.django_db
def test_reports_show_the_hidden_board_to_the_owner_and_the_insider(world: World) -> None:
    """K400.2/K400.3/K410: an Owner reports on every board, a team leader
    on their teams' boards, any other member on the boards they open, so
    the insider (board member, team member or leader) sees the hidden
    board; the member does not (test_no_list_shows_the_private_board_to_a_member)."""
    url = reverse("tasks:reports") + "?view=boards&days=90"

    assert MARKER in _page(_signed_in(world.owner), url)
    assert MARKER in _page(_signed_in(world.insider), url)


@pytest.mark.integration
@pytest.mark.django_db
def test_reports_by_column_names_the_hidden_board_only_to_who_opens_it(world: World) -> None:
    """K407.2: ?board= is read by the view, not the middleware. The hidden
    board's columns show to the Owner and the insider; the member gets
    404, as for a board that does not exist, and the board picker never
    lists it to them."""
    named = reverse("tasks:reports") + f"?view=columns&days=90&board={world.ids['board_id']}"
    picker = reverse("tasks:reports") + "?view=columns&days=90"

    assert MARKER in _page(_signed_in(world.owner), named)
    assert MARKER in _page(_signed_in(world.insider), named)
    assert MARKER in _page(_signed_in(world.insider), picker)
    response = _signed_in(world.member).get(named)
    assert response.status_code == 404
    assert MARKER not in response.content.decode()


@pytest.mark.integration
@pytest.mark.django_db
def test_reports_by_person_show_a_member_only_their_own_row(world: World) -> None:
    """K410: on a board they both open, a member sees its whole numbers but
    no one else's row; the Owner sees every row. A member who leads
    another team (other_leader) opens this board as a member (K415)."""
    done = ColumnFactory.create(board_id=world.open_board, name="Done").id
    for who in (world.owner, world.insider, world.member):
        task = TaskFactory.create(
            column_id=world.open_column, board_id=world.open_board, title="Moved"
        )
        move_task.execute(world.workspace_id, task.id, done, actor=Actor.person(who.pk))
    url = reverse("tasks:reports") + "?view=people&days=90"

    member = _page(_signed_in(world.member), url)
    owner = _page(_signed_in(world.owner), url)

    assert _rows(member) == {world.member.pk: {"Open"}}
    assert set(_rows(owner)) == {world.owner.pk, world.insider.pk, world.member.pk}


def _rows(html: str) -> dict[int, set[str]]:
    """The Reports page's rows by person: person id → their boards' names."""
    rows: dict[int, set[str]] = {}
    for chunk in html.split('data-person="person:')[1:]:
        person, rest = chunk.split('"', 1)
        rows[int(person)] = set(re.findall(r"<span>([^<]+)</span></a></th>", rest))
    return rows


@pytest.mark.integration
@pytest.mark.django_db
def test_reports_by_person_show_a_leader_others_rows_only_on_their_teams_boards(
    world: World,
) -> None:
    """K415: the member leads team X and was added to team Z's board. On
    Z's board they see only their own row, though the insider and the Owner
    work there too; on X's board, the insider's row. Still never the
    hidden board."""
    led, shared = led_and_shared(
        world.workspace_id, leader=world.member.pk, colleague=world.insider.pk
    )
    for board, who in (
        (led, world.insider),
        (shared, world.insider),
        (shared, world.owner),
        (shared, world.member),
    ):
        task = TaskFactory.create(column_id=board.first, board_id=board.id, title="Moved")
        move_task.execute(world.workspace_id, task.id, board.done, actor=Actor.person(who.pk))
    people = reverse("tasks:reports") + "?view=people&days=90"
    boards = reverse("tasks:reports") + "?view=boards&days=90"

    leader = _page(_signed_in(world.member), people)

    assert _rows(leader) == {world.member.pk: {"Shared"}, world.insider.pk: {"Led"}}
    assert MARKER not in leader
    by_board = _page(_signed_in(world.member), boards)
    assert f'data-board="{shared.id}"' in by_board
    assert MARKER not in by_board
    owner = _rows(_page(_signed_in(world.owner), people))
    assert owner[world.insider.pk] == {"Led", "Shared"}


@pytest.mark.integration
@pytest.mark.django_db
def test_a_private_board_in_a_query_is_not_found(world: World) -> None:
    """The welcome's last step names its board in the query, which the
    middleware does not read: the view checks it."""
    url = reverse("boards:welcome_ready") + f"?board={world.ids['board_id']}"

    response = _signed_in(world.member).get(url)

    assert response.status_code == 404
    assert MARKER not in response.content.decode()


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.parametrize("by", ["session", "token"])
def test_a_private_file_downloads_only_for_who_opens_its_board(world: World, by: str) -> None:
    """K395.5: tasks:attachment has no sign-in of its own (PUBLIC): a person
    by session or an MCP token of the workspace, which reads with its
    person's access."""
    url = reverse(
        "tasks:attachment",
        kwargs={"attachment_id": world.ids["attachment_id"], "filename": "file.png"},
    )

    def download(user: User) -> int:
        if by == "session":
            return _signed_in(user).get(url).status_code
        token = issue_workspace_token.execute(
            world.workspace_id, f"CI {user.pk}", actor=Actor.person(user.pk)
        ).raw
        return Client().get(url, headers={"Authorization": f"Bearer {token}"}).status_code

    assert (download(world.member), download(world.insider)) == (404, 200)


@pytest.mark.integration
@pytest.mark.django_db
def test_a_mention_on_a_private_board_never_reaches_the_person(world: World) -> None:
    """K395.5 (Review 21376): the owner mentioned the member on the private
    board (see world). The mention stays in the card's text, where only
    those who open the board read it; the member is told nowhere: not in
    the @ panel, its count, nor the browser notifications of a board they
    have open."""
    set_notification_preferences.execute(
        world.workspace_id, world.member.pk, NotificationPreferences(browser=True, sound=True)
    )
    client = _signed_in(world.member)
    notifications = client.get(
        reverse("tasks:board_notifications", kwargs={"board_id": world.open_board})
    )
    panel = client.post(reverse("tasks:mentions_seen"), {"until": 0}, headers=HTMX)

    assert notifications.json()["mentions"] == []
    assert 'data-new="0"' in panel.content.decode()
    assert (
        list_my_mentions.execute(
            world.workspace_id, world.member.pk, within={world.open_board}
        ).items
        == ()
    )


def _offered(html: str) -> tuple[set[str], set[str]]:
    """Who the card offers: the assignee picker's people, and the @
    autocomplete's people (K412)."""
    picker = set(re.findall(r'<option value="(person:\d+)">', html))
    found = re.search(
        r'<script id="mention-candidates" type="application/json">(.*?)</script>', html
    )
    assert found is not None
    mention = {c["ref"] for c in json.loads(found.group(1)) if c["kind"] == "person"}
    return picker, mention


@pytest.mark.integration
@pytest.mark.django_db
def test_the_card_offers_only_who_opens_its_board(world: World) -> None:
    """K412: on the hidden board's card, the assignee picker and the @
    offer the owner and the insider, never the member who does not open
    it; on the open board's card, everyone."""
    client = _signed_in(world.owner)
    hidden = _page(client, reverse("tasks:detail", kwargs={"task_id": world.ids["task_id"]}))
    shown = _page(client, reverse("tasks:detail", kwargs={"task_id": world.open_task}))
    openers = {f"person:{world.owner.pk}", f"person:{world.insider.pk}"}

    assert _offered(hidden) == (openers, openers)
    everyone = openers | {f"person:{world.member.pk}"}
    assert _offered(shown) == (everyone, everyone)


@pytest.mark.integration
@pytest.mark.django_db
def test_form_ids_within_reach_or_none_pass(world: World, rf: RequestFactory) -> None:
    request = rf.post("/")
    request.user = world.insider

    def refused(task_id: int) -> Exception:
        return AssertionError(f"refused {task_id}")

    check_form_ids(request, check_reach.task, None, refused)
    check_form_ids(request, check_reach.task, [world.ids["task_id"], world.open_task], refused)


def _board(workspace_id: int, name: str, visibility: BoardVisibility, team_id: int) -> int:
    """A board with its one column, as every real board has."""
    board = BoardFactory.create(
        workspace_id=workspace_id, name=name, visibility=visibility, team_id=team_id
    )
    ColumnFactory.create(board=board)
    return board.id


@dataclass(frozen=True)
class TeamWorld:
    workspace_id: int
    owner: int
    person: User
    boards: dict[str, int]


def _team_boards(*, leads: bool) -> TeamWorld:
    """A Member in team X, its leader when `leads`, and team X's Team and
    Private boards plus another team's Team board, by name."""
    workspace_id = WorkspaceFactory.create().id
    owner = MembershipFactory.create(workspace_id=workspace_id, role=Role.OWNER).user_id
    person = MembershipFactory.create(workspace_id=workspace_id, role=Role.MEMBER).user
    mine, theirs = TeamFactory.create_batch(2, workspace_id=workspace_id)
    TeamMemberFactory.create(team=mine, person=person, is_leader=leads)
    shapes = {
        f"Ours {MARKER}": (BoardVisibility.TEAM, mine.id),
        f"Our private {MARKER}": (BoardVisibility.PRIVATE, mine.id),
        f"Theirs {MARKER}": (BoardVisibility.TEAM, theirs.id),
    }
    boards = {
        name: _board(workspace_id, name, visibility, team_id)
        for name, (visibility, team_id) in shapes.items()
    }
    return TeamWorld(workspace_id, owner, person, boards)


def _opens(client: Client, boards: dict[str, int]) -> set[str]:
    """The boards whose page opens, checked against the board list."""
    opened = set()
    for name, board_id in boards.items():
        url = reverse("boards:board", kwargs={"board_id": board_id})
        status = client.get(url, follow=True).status_code
        assert status in (200, 404), (name, status)
        if status == 200:
            opened.add(name)
    listed = {name for name in boards if name in _page(client, reverse("core:my_boards"))}
    assert listed == opened
    return opened


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.parametrize("leads", [False, True], ids=["member", "leader"])
def test_a_team_opens_its_team_board_and_its_leader_every_board_of_it(leads: bool) -> None:
    """K398 (request 449, decision 5; request 464, default 1): the team
    opens its Team board, its leader also its Private one, nobody another
    team's board."""
    team = _team_boards(leads=leads)

    expected = {f"Ours {MARKER}"} | ({f"Our private {MARKER}"} if leads else set())
    assert _opens(_signed_in(team.person), team.boards) == expected


@pytest.mark.integration
@pytest.mark.django_db
def test_a_person_in_two_teams_opens_the_team_boards_of_both() -> None:
    workspace = WorkspaceFactory.create()
    person = MembershipFactory.create(workspace=workspace, role=Role.MEMBER).user
    boards = {}
    for name in (f"Growth {MARKER}", f"Dev {MARKER}"):
        team = TeamFactory.create(workspace=workspace)
        TeamMemberFactory.create(team=team, person=person)
        boards[name] = _board(workspace.id, name, BoardVisibility.TEAM, team.id)

    assert _opens(_signed_in(person), boards) == set(boards)


@pytest.mark.integration
@pytest.mark.django_db
def test_a_person_who_left_opens_no_team_board_through_a_stale_team_row() -> None:
    """Request 464, default 6: who leaves the workspace leaves its teams.
    Removing a member leaves their team rows behind today; such a row
    opens nothing, not even as the team's leader."""
    team = _team_boards(leads=True)
    remove_member.execute(team.workspace_id, team.person.pk, actor=Actor.person(team.owner))
    client = _signed_in(team.person)

    for board_id in team.boards.values():
        url = reverse("boards:board", kwargs={"board_id": board_id})
        response = client.get(url, follow=True)
        assert response.status_code != 200 or MARKER not in response.content.decode()
        assert MARKER not in response.content.decode(errors="replace")
    assert MARKER not in client.get(reverse("core:my_boards"), follow=True).content.decode()
