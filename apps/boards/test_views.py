import html
import re
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.contrib.auth.models import User
from django.core.cache import caches
from django.test import Client, override_settings
from pytest_django import DjangoAssertNumQueries

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._page_helpers import board_page, card_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import (
    create_board,
    get_board,
    get_watch_key,
    keep_it_running,
    list_boards,
    list_columns,
    set_column_trigger,
    update_board,
)
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.dispatches.models import WebhookDelivery
from apps.integrations.usecases import create_integration, list_integrations
from apps.mcp.tools import create_task as create_task_tool
from apps.playbooks.domain.entities import Document
from apps.playbooks.usecases import update_playbook
from apps.tasks._stalled_helpers import quiet_for
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import (
    add_comment,
    archive_task,
    assign_task,
    create_task,
    get_task,
    move_task,
    request_approval,
    set_agent_status,
    unarchive_task,
)
from apps.workspaces.factories import (
    MembershipFactory,
    UserFactory,
    WorkspaceFactory,
    a_person,
)
from core._brand_helpers import assert_beta_beside_the_logo_link

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

HTMX = {"HX-Request": "true"}
# K124: what the card says while an agent works on it (approval #47, option c).
WORKING_WORD = '<span class="font-semibold text-ok" aria-hidden="true">working</span>'


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def workspace_id_of(user: User) -> int:
    return user.membership.workspace_id


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardView:
    def test_renders_the_board_full_screen(self, client: Client, person: User) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Prospecting"))
        client.force_login(person)

        response = client.get(board_page(board.id))

        assert response.status_code == 200
        assert response.context["board"] == board
        assert "boards/board.html" in [t.name for t in response.templates]
        html = response.content.decode()
        assert '<h1 class="truncate">Prospecting</h1>' in html
        assert "<title>Prospecting · Symban</title>" in html
        assert 'aria-label="Symban home"' in html
        # K183: inside the app the logo goes to the app's home, not the site.
        assert '<a href="/boards/" class="rounded-[var(--radius-sm)]' in html
        # K408.2: below 640px the logo leaves the bar; the switcher leads home
        # and the avatar menu says "beta".
        assert re.search(
            r'<div class="flex-none max-sm:hidden">\s*<div class="brand brand-square">', html
        )
        assert re.search(r'<a href="/boards/" class="[^"]* sm:hidden">\u2039 My boards</a>', html)
        assert re.search(r'<p class="[^"]* sm:hidden">Symban beta</p>', html)

    def test_loads_the_compact_card_script_before_the_live_board(
        self, client: Client, person: User
    ) -> None:
        # K163: live.js hands the fresh modal to tasks/compact.js before a swap.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Prospecting"))
        client.force_login(person)

        html = client.get(board_page(board.id)).content.decode()

        assert html.index("/static/tasks/compact.js") < html.index("/static/tasks/live.js")

    def test_another_workspace_board_is_404(self, client: Client, person: User) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        client.force_login(person)

        response = client.get(board_page(theirs.id))

        assert response.status_code == 404
        assert b"Secret" not in response.content

    def test_missing_board_is_404(self, client: Client, person: User) -> None:
        client.force_login(person)

        assert client.get("/b/999999/").status_code == 404

    def test_anonymous_is_sent_to_login(self, client: Client) -> None:
        response = client.get("/b/1/")

        assert response.status_code == 302
        assert response["Location"] == "/login/?next=/b/1/"

    def test_home_reopens_the_last_board(self, client: Client, person: User) -> None:
        workspace_id = workspace_id_of(person)
        create_board.execute(workspace_id, BoardData(name="Dev"))
        sales = create_board.execute(workspace_id, BoardData(name="Sales"))
        client.force_login(person)
        client.get(board_page(sales.id))

        response = client.get("/boards/")

        assert response.status_code == 302
        assert response["Location"] == f"{board_page(sales.id)}"

    def test_the_board_page_reads_in_a_fixed_number_of_queries(
        self, client: Client, person: User, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        # K70: last activity and stalled work come with the queries the board
        # already makes, never one per card.
        workspace_id = workspace_id_of(person)
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        todo = list_columns.execute(workspace_id, board.id)[0]
        for n in range(3):
            task = create_task.execute(
                workspace_id, todo.id, TaskData(title=f"T{n}"), actor=a_person()
            )
            agent = Actor.agent(AgentFactory.create(board=board).id)
            assign_task.execute(workspace_id, task.id, agent, actor=agent)
            set_agent_status.execute(agent, task.id, AgentStatus.WORKING)
            request_approval.execute(agent, workspace_id, task.id, "Go?", None, f"e{n}")
        client.force_login(person)

        # K85.3: one more for the cards' attachment counts, not one per card.
        # K134.1: one more for the integrations each column's removal moves.
        # K158.2: one more for every card's labels, not one per card.
        # K158.3: one more for the board's label list (Filter), not one per
        # card. The filter itself is those tags in memory, same OR as
        # list_tasks(tag_ids), so the unfiltered totals cost no second read.
        # K180: ten more for the agents chip, get_board_summary's constant
        # count (the same use case as the MCP tool, ADR-001).
        # K219.3: one more for the account menu's photo.
        # K212.3: two more for the board's dependencies, one for the cards'
        # chips and one in get_board_summary, not one per card.
        # K157.6: one more to tell an archived board (which opens its
        # summary instead); K403.2 dropped the switcher's "Archived boards
        # (n)" and its count.
        # K115.5: two more for the @ button, the person's cursor and their
        # newest mentions (no count query while the list holds them all).
        # K257.4: three more for the card field chips: the cards' values,
        # and the on-card fields in the board's version and in
        # get_board_summary's, not one per card.
        # K276.2: one more for the board's fields ("+ Add field filter"); a
        # field filter reads its values in one more, whatever the cards.
        # K320: two more for the setup banner, the workspace's first agent
        # entry and whether an AI is connected, whatever the workspace.
        # K345: one more to check the URL is the board's friendly one.
        # K395.4: six more for access, whatever the board: three to check
        # the URL's board (the workspace, the person's role, the board) and
        # three for the boards the person opens, which the lists show.
        # K395.6: one more to tell an Owner (the switcher's "Owner access").
        # K400.2: one more for the account menu's "Reports" (the person's
        # role, can_read_reports). Not the K395.6 one reused: that is this
        # board's access rule, and who reads Reports grows with team leaders
        # (K400.3), so the menu asks its own rule, in one query.
        with django_assert_num_queries(59):
            response = client.get(board_page(board.id))

        assert response.status_code == 200

    def test_shows_beta_under_the_logo(self, client: Client, person: User) -> None:
        # K255; K408.2: below 640px the brand is hidden, "beta" is in the avatar menu.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Prospecting"))

        html = _board_html(client, person, board.id)

        assert_beta_beside_the_logo_link(html, "square")


def create_boards(user: User, *names: str) -> list[int]:
    return [create_board.execute(workspace_id_of(user), BoardData(name=n)).id for n in names]


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardSwitcher:
    def test_lists_the_workspace_boards_and_marks_the_current_one(
        self, client: Client, person: User
    ) -> None:
        dev, sales = create_boards(person, "Dev", "Sales")
        create_board.execute(WorkspaceFactory.create().id, BoardData(name="Their board"))
        client.force_login(person)

        html = client.get(board_page(sales)).content.decode()

        assert f'href="{board_page(dev)}"' in html
        assert f'href="{board_page(sales)}" aria-current="page"' in html
        assert "Their board" not in html
        assert 'aria-label="Current board: Sales. Switch board"' in html

    def test_hides_the_search_below_four_boards(self, client: Client, person: User) -> None:
        first, *_ = create_boards(person, "A", "B", "C")
        client.force_login(person)

        # The board's own card search (K443) is always there; not this one.
        assert b'aria-label="Search boards"' not in client.get(board_page(first)).content

    def test_shows_the_search_from_four_boards(self, client: Client, person: User) -> None:
        first, *_ = create_boards(person, "A", "B", "C", "D")
        client.force_login(person)

        html = client.get(board_page(first)).content.decode()

        assert 'aria-label="Search boards"' in html
        assert f'hx-get="/b/{first}/switcher/"' in html

    def test_search_returns_only_matching_boards(self, client: Client, person: User) -> None:
        sales, presales, dev = create_boards(person, "Sales", "Presales", "Dev")
        client.force_login(person)

        response = client.get(f"/b/{dev}/switcher/", {"q": " SAL "})

        assert response.status_code == 200
        assert "base.html" not in [t.name for t in response.templates]
        html = response.content.decode()
        assert f'href="{board_page(presales)}"' in html
        assert f'href="{board_page(sales)}"' in html
        assert f'href="{board_page(dev)}"' not in html

    def test_search_without_match_says_so(self, client: Client, person: User) -> None:
        (dev,) = create_boards(person, "Dev")
        client.force_login(person)

        response = client.get(f"/b/{dev}/switcher/", {"q": "zzz"})

        assert b"No boards found" in response.content
        assert b"href=" not in response.content

    def test_search_rejects_an_overlong_query(self, client: Client, person: User) -> None:
        (dev,) = create_boards(person, "Dev")
        client.force_login(person)

        response = client.get(f"/b/{dev}/switcher/", {"q": "x" * 81})

        assert response.status_code == 400

    def test_new_board_entry_opens_the_create_form(self, client: Client, person: User) -> None:
        (dev,) = create_boards(person, "Dev")
        client.force_login(person)

        html = client.get(board_page(dev)).content.decode()

        assert 'href="/boards/new/"' in html
        assert "+ New board" in html

    def test_loads_the_switcher_script(self, client: Client, person: User) -> None:
        (dev,) = create_boards(person, "Dev")
        client.force_login(person)

        assert b"/static/boards/switcher.js" in client.get(board_page(dev)).content


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardColumns:
    def test_renders_the_columns_left_to_right(self, client: Client, person: User) -> None:
        (board_id,) = create_boards(person, "Sales")
        client.force_login(person)

        response = client.get(board_page(board_id))

        columns = [item.column for item in response.context["columns"]]
        assert [c.name for c in columns] == ["To do", "Doing", "Done"]
        html = response.content.decode()
        positions = [html.index(f'<section aria-labelledby="column-{c.pk}"') for c in columns]
        assert positions == sorted(positions)

    def test_renders_each_task_as_a_card_in_its_column(self, client: Client, person: User) -> None:
        workspace_id = workspace_id_of(person)
        (board_id,) = create_boards(person, "Sales")
        todo, doing, _done = list_columns.execute(workspace_id, board_id)
        create_task.execute(workspace_id, todo.id, TaskData(title="Lead A"), actor=a_person())
        create_task.execute(workspace_id, todo.id, TaskData(title="Lead <B>"), actor=a_person())
        create_task.execute(workspace_id, doing.id, TaskData(title="Call Acme"), actor=a_person())
        client.force_login(person)

        response = client.get(board_page(board_id))

        assert [
            (i.column.name, [t.title for t in i.tasks]) for i in response.context["columns"]
        ] == [
            ("To do", ["Lead A", "Lead <B>"]),
            ("Doing", ["Call Acme"]),
            ("Done", []),
        ]
        html = response.content.decode()
        assert "Lead &lt;B&gt;" in html
        todo_html = html[
            html.index(f'id="column-{todo.pk}"') : html.index(f'id="column-{doing.pk}"')
        ]
        assert todo_html.count("data-task=") == 2
        assert (
            f'<span id="count-{todo.pk}" class="font-medium text-text-3" aria-label="2 tasks">2</span>'
            in todo_html
        )

    def test_card_shows_assignees_and_a_working_dot_on_the_agent_avatar(
        self, client: Client, person: User
    ) -> None:
        board_id, task_id = _card_with_agents(person, AgentStatus.WORKING, AgentStatus.NONE)
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert "background-color: var(--agent-orange)" in card
        assert "background-color: var(--agent-blue)" in card
        assert "3 assignees" in card
        sr_only = re.search(r'<span class="sr-only">Assignees: ([^<]*)</span>', card)
        assert sr_only is not None
        assert sr_only[1].startswith("SDR Agent (working), Code Agent, ")
        # K63: no tooltip; the row sits under the card's link layer.
        assert 'title="Assignees:' not in card
        assert card.count('<span class="avatar-signal st-working" aria-hidden="true"></span>') == 1
        # The dot sits inside the SDR avatar, the first one.
        assert 'var(--agent-orange)">S<span class="avatar-signal st-working"' in card
        # K124: the word "working" in green, next to the names, like "Error".
        assert re.search(r"3 assignees</span></span>\s*" + re.escape(WORKING_WORD), card)
        assert card.count(">working<") == 1
        assert 'class="status ' not in card
        # The K110 stripe is gone, with its slot: the title comes first.
        assert "stripe" not in card
        assert re.search(r"data-card>\s*<h3 ", card)

    def test_card_marks_assignees_so_live_motion_can_find_them(
        self, client: Client, person: User
    ) -> None:
        # K159: the lap and the pop need the agent on today's stacked avatar,
        # and a comment only moves the activity stamp. The layout is unchanged.
        board_id, task_id = _card_with_agents(person, AgentStatus.WORKING, AgentStatus.NONE)
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()
        card = _card_html(html, task_id)

        assert "data-assignee-row" in card
        assert 'data-assignee="agent:' in card
        assert 'data-signal="working"' in card
        assert 'data-activity="' in card
        assert re.search(r"data-card>\s*<h3 ", card)
        assert html.index("/static/tasks/motion.js") < html.index("/static/tasks/live.js")

    def test_card_says_working_for_any_working_agent_not_only_the_first(
        self, client: Client, person: User
    ) -> None:
        # SDR Agent was assigned first but only Code Agent works.
        board_id, task_id = _card_with_agents(person, AgentStatus.STOPPED, AgentStatus.WORKING)
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert card.count(WORKING_WORD) == 1

    def test_card_with_a_failed_agent_says_error_not_working(
        self, client: Client, person: User
    ) -> None:
        board_id, task_id = _card_with_agents(person, AgentStatus.ERROR)
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert ">Error<" in card
        assert ">working<" not in card

    def test_card_without_an_agent_says_nothing(self, client: Client, person: User) -> None:
        board_id, task_id = _card_with_agents(person)
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert "Assignees: " in card
        assert ">working<" not in card

    @pytest.mark.parametrize("status", [AgentStatus.STOPPED, AgentStatus.NONE])
    def test_card_shows_nothing_for_a_stopped_or_idle_agent(
        self, client: Client, person: User, status: AgentStatus
    ) -> None:
        board_id, task_id = _card_with_agents(person, status, status)
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert "avatar-signal" not in card
        assert ">working<" not in card
        assert "stopped" not in card
        assert "Error" not in card
        assert "Assignees: SDR Agent, Code Agent, " in card

    def test_card_shows_an_error_badge_and_says_error(self, client: Client, person: User) -> None:
        board_id, task_id = _card_with_agents(person, AgentStatus.NONE, AgentStatus.ERROR)
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert (
            'var(--agent-blue)">C<span class="avatar-signal st-error" aria-hidden="true">!</span>'
            in card
        )
        assert (
            card.count('<span class="font-semibold text-err" aria-hidden="true">Error</span>') == 1
        )
        assert "Assignees: SDR Agent, Code Agent (error), " in card

    def test_earlier_avatars_stack_above_later_ones_in_assignment_order(
        self, client: Client, person: User
    ) -> None:
        board_id, task_id = _card_with_agents(person, AgentStatus.NONE, AgentStatus.WORKING)
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        layers = re.findall(r'style="z-index: (\d+)[;"]', card)
        assert layers == ["4", "3", "2"]
        # Order follows assignment, not status: the working Code Agent stays second.
        assert card.index("background-color: var(--agent-orange)") < card.index(
            "background-color: var(--agent-blue)"
        )

    @pytest.mark.parametrize(
        ("hidden", "signal"),
        [
            ((AgentStatus.STOPPED, AgentStatus.WORKING, AgentStatus.ERROR), "st-error"),
            ((AgentStatus.STOPPED, AgentStatus.WORKING), "st-working"),
            ((AgentStatus.STOPPED, AgentStatus.NONE), None),
        ],
    )
    def test_the_plus_bubble_takes_the_strongest_hidden_signal(
        self, client: Client, person: User, hidden: tuple[AgentStatus, ...], signal: str | None
    ) -> None:
        board_id, task_id = _card_with_agents(person, AgentStatus.NONE, AgentStatus.NONE, *hidden)
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        bubble = re.search(r'z-index: 1">\+(\d+)(.*?)</span></span>', card, re.S)
        assert bubble is not None
        assert bubble[1] == str(len(hidden))
        if signal is None:
            assert "avatar-signal" not in card
        else:
            assert bubble[2].startswith(f'<span class="avatar-signal {signal}"')
            assert card.count("avatar-signal") == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestStalledCard:
    """K70: a working agent on a card quiet for over 30 min."""

    STALLED_DOT = '<span class="avatar-signal st-stalled" aria-hidden="true"></span>'
    BADGE = (
        '<p class="mt-1.5 inline-block max-w-full rounded-full border border-wait-border '
        'bg-wait-soft px-2 py-px text-[11.5px] font-semibold text-wait" data-stalled>'
        "No activity for 34 min</p>"
    )

    def test_shows_the_badge_and_a_hollow_dot(self, client: Client, person: User) -> None:
        board_id, task_id = _card_with_agents(person, AgentStatus.WORKING, AgentStatus.NONE)
        quiet_for(task_id, timedelta(minutes=34))
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert card.count(self.BADGE) == 1
        assert 'var(--agent-orange)">S' + self.STALLED_DOT in card
        assert "st-working" not in card
        # K124: the badge speaks for a stalled card, not the word "working".
        assert ">working<" not in card
        assert "Assignees: SDR Agent (working, no activity for 34 min), Code Agent, " in card

    def test_a_recent_card_has_neither(self, client: Client, person: User) -> None:
        board_id, task_id = _card_with_agents(person, AgentStatus.WORKING, AgentStatus.NONE)
        quiet_for(task_id, timedelta(minutes=29))
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert "data-stalled" not in card
        assert "st-stalled" not in card
        assert "st-working" in card
        assert card.count(WORKING_WORD) == 1

    def test_the_board_says_when_the_first_working_card_will_stall(
        self, client: Client, person: User
    ) -> None:
        board_id, task_id = _card_with_agents(person, AgentStatus.WORKING, AgentStatus.NONE)
        quiet_since = quiet_for(task_id, timedelta(minutes=10))
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        stalls_at = int((quiet_since + timedelta(minutes=30)).timestamp())
        assert f'<div id="board-content" data-stalls-at="{stalls_at}" ' in html

    def test_a_board_with_nothing_to_stall_names_no_time(
        self, client: Client, person: User
    ) -> None:
        board_id, _ = _card_with_agents(person, AgentStatus.STOPPED, AgentStatus.NONE)
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        assert '<div id="board-content" ' in html
        assert "data-stalls-at" not in html

    def test_a_card_waiting_on_you_has_no_badge(self, client: Client, person: User) -> None:
        board_id, task_id = _card_with_agents(person, AgentStatus.WORKING, AgentStatus.NONE)
        sdr = AgentFactory.create(board_id=board_id, name="Asker")
        request_approval.execute(
            Actor.agent(sdr.id), workspace_id_of(person), task_id, "Go?", None, "k70"
        )
        quiet_for(task_id, timedelta(minutes=34))
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert "Waiting on you" in card
        assert "data-stalled" not in card

    def test_a_waiting_card_marks_its_question_for_live_motion(
        self, client: Client, person: User
    ) -> None:
        # K162: tasks/motion.js tells a re-ask from a new request by this text.
        board_id, task_id = _card_with_agents(person, AgentStatus.WORKING)
        sdr = AgentFactory.create(board_id=board_id, name="Asker")
        request_approval.execute(
            Actor.agent(sdr.id), workspace_id_of(person), task_id, "Ship **it**?", None, "k162"
        )
        client.force_login(person)

        card = _card_html(client.get(board_page(board_id)).content.decode(), task_id)

        assert re.search(r"<p [^>]*data-wait-question[^>]*>Ship it\?</p>", card)


def _card_with_agents(person: User, *statuses: AgentStatus) -> tuple[int, int]:
    """A task with agents SDR Agent (orange), Code Agent (blue), then one
    "Agent <n>" per extra status, then the person; each agent reports its
    status. Returns (board id, task id)."""
    workspace_id = workspace_id_of(person)
    (board_id,) = create_boards(person, "Sales")
    todo = list_columns.execute(workspace_id, board_id)[0]
    task = create_task.execute(workspace_id, todo.id, TaskData(title="Call Acme"), actor=a_person())
    names = [("SDR Agent", "orange"), ("Code Agent", "blue")]
    names += [(f"Agent {n}", "green") for n in range(3, len(statuses) + 1)]
    agents = [
        AgentFactory.create(workspace_id=workspace_id, name=name, color=color)
        for name, color in names[: len(statuses)]
    ]
    for agent in agents:
        assign_task.execute(
            workspace_id, task.id, Actor.agent(agent.id), actor=Actor.agent(agent.id)
        )
    assign_task.execute(
        workspace_id, task.id, Actor.person(person.id), actor=Actor.person(person.id)
    )
    for agent, status in zip(agents, statuses, strict=True):
        if status is not AgentStatus.NONE:
            set_agent_status.execute(Actor.agent(agent.id), task.id, status)
    return board_id, task.id


def _card_html(html: str, task_id: int) -> str:
    card = html[html.index(f'data-task="{task_id}"') :]
    return card[: card.index("</article>")]


def _ask(person: User, board_id: int, title: str, question: str, event_id: str) -> int:
    workspace_id = workspace_id_of(person)
    column = list_columns.execute(workspace_id, board_id)[0]
    task = create_task.execute(workspace_id, column.id, TaskData(title=title), actor=a_person())
    sdr = AgentFactory.create(board_id=board_id, name=f"SDR {event_id}")
    request_approval.execute(Actor.agent(sdr.id), workspace_id, task.id, question, None, event_id)
    return task.id


def _pill(html: str) -> str:
    match = re.search(r'<details id="waiting".*?</details>', html, re.S)
    assert match is not None
    return match[0]


def _pill_span(html: str) -> str:
    """The pill's own tag: its classes say amber or neutral."""
    match = re.search(r'<span id="waiting-pill"[^>]*>', html)
    assert match is not None
    return match[0]


@pytest.mark.integration
@pytest.mark.django_db
class TestWaitingOnYou:
    def test_amber_counts_this_board_and_a_gray_plus_counts_the_others(
        self, client: Client, person: User
    ) -> None:
        # K161: amber means this board only; the other boards are a gray +N.
        sales = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        ops = create_board.execute(workspace_id_of(person), BoardData(name="Ops"))
        email = _ask(person, sales.id, "Email Acme", "Send the email?", "e1")
        case = _ask(person, ops.id, "Case study", "Publish it?", "e2")
        _ask(person, ops.id, "Deck", "Share it?", "e3")
        client.force_login(person)

        pill = _pill(client.get(board_page(sales.id)).content.decode())

        assert "bg-wait-soft" in _pill_span(pill)
        assert re.search(r"<b [^>]*data-waiting-here>1</b>", pill)
        assert re.search(r"<b [^>]*data-waiting-elsewhere>\+2</b>", pill)
        assert '<span class="sr-only">1 waiting on this board, 2 on other boards</span>' in pill
        assert f'href="{card_page(email)}"' in pill and f'href="{card_page(case)}"' in pill
        assert "Send the email?" in pill and "Publish it?" in pill

    def test_the_menu_lists_this_board_first_then_the_others_by_board(
        self, client: Client, person: User
    ) -> None:
        sales = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        ops = create_board.execute(workspace_id_of(person), BoardData(name="Ops"))
        _ask(person, ops.id, "Case study", "Publish it?", "e1")
        _ask(person, sales.id, "Email Acme", "Send the email?", "e2")
        _ask(person, ops.id, "Deck", "Share it?", "e3")
        client.force_login(person)

        menu = _pill(client.get(board_page(sales.id)).content.decode())
        menu = menu[menu.index('id="waiting-list"') :]

        order = ["This board", "Email Acme", "Other boards", "Ops", "Case study", "Deck"]
        assert [menu.index(text) for text in order] == sorted(menu.index(text) for text in order)
        assert f'aria-labelledby="waiting-board-{ops.id}"' in menu

    def test_with_nothing_here_the_pill_stays_neutral_with_the_others_gray(
        self, client: Client, person: User
    ) -> None:
        # The owner's reply on K161 (request 135): when only other boards wait,
        # not much emphasis. Neutral pill, "Nothing here", a gray +N.
        sales = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        ops = create_board.execute(workspace_id_of(person), BoardData(name="Ops"))
        _ask(person, ops.id, "Case study", "Publish it?", "e1")
        client.force_login(person)

        pill = _pill(client.get(board_page(sales.id)).content.decode())

        assert "bg-wait" not in _pill_span(pill)
        assert "data-waiting-here" not in pill
        assert re.search(r'max-lg:hidden" aria-hidden="true">Nothing here</span>', pill)
        assert re.search(
            r"<b [^>]*border-border bg-surface-2[^>]*data-waiting-elsewhere>\+1</b>", pill
        )
        assert (
            '<span class="sr-only">Nothing waiting on this board, 1 on other boards</span>' in pill
        )
        assert "Nothing waiting on this board." in pill and "Publish it?" in pill

    def test_the_poll_keeps_the_focusable_summary_in_place(
        self, client: Client, person: User
    ) -> None:
        # The counter polls nothing itself: the board's poll (/live, K38)
        # carries the pill and the list out of band, so the <summary> a
        # keyboard user may be focused on is never replaced.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        pill = _pill(client.get(board_page(board.id)).content.decode())

        details = re.match(r"<details [^>]*>", pill)
        assert details is not None
        assert "hx-get" not in details[0]
        assert re.search(r'<summary [^>]*>\s*<span id="waiting-pill"', pill)
        assert 'id="waiting-list"' in pill
        assert "hx-swap-oob" not in pill

    def test_nothing_waiting_on_any_board_hides_the_pill(
        self, client: Client, person: User
    ) -> None:
        # The owner on K180 (comment 6099): show it only when some card on some
        # board waits. The <details> stays for the poll to bring it back:
        # app.css hides it while its pill says nothing waits anywhere.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        pill = _pill(client.get(board_page(board.id)).content.decode())

        assert re.search(r'<span id="waiting-pill"[^>]* data-waiting-none', pill)
        assert "Nothing waiting on you" not in pill

    def test_waiting_only_elsewhere_keeps_the_pill(self, client: Client, person: User) -> None:
        sales = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        ops = create_board.execute(workspace_id_of(person), BoardData(name="Ops"))
        _ask(person, ops.id, "Case study", "Publish it?", "e1")
        client.force_login(person)

        pill = _pill(client.get(board_page(sales.id)).content.decode())

        assert "data-waiting-none" not in pill
        assert "Nothing here" in pill

    def test_switcher_shows_the_count_per_board(self, client: Client, person: User) -> None:
        sales = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        create_board.execute(workspace_id_of(person), BoardData(name="Ops"))
        _ask(person, sales.id, "A", "Go?", "e1")
        _ask(person, sales.id, "B", "Go?", "e2")
        client.force_login(person)

        html = client.get(board_page(sales.id)).content.decode()

        options = html[html.index("data-switcher-options") :]
        assert options.count('<span class="sr-only">2 waiting on you</span>') == 1
        assert "waiting on you" not in options.split("Ops")[1].split("</li>")[0]

    def test_a_supersede_does_not_change_the_count_and_shows_the_new_question(
        self, client: Client, person: User
    ) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        task_id = _ask(person, board.id, "Email", "Old question?", "e1")
        sdr = AgentFactory.create(workspace_id=workspace_id_of(person), name="Again")
        request_approval.execute(
            Actor.agent(sdr.id), workspace_id_of(person), task_id, "New question?", None, "e2"
        )
        client.force_login(person)

        pill = _pill(client.get(board_page(board.id)).content.decode())

        assert re.search(r"<b [^>]*data-waiting-here>1</b>", pill)
        assert "New question?" in pill and "Old question?" not in pill


@pytest.mark.integration
@pytest.mark.django_db
class TestTriggerColumns:
    def _board(self, person: User) -> tuple[int, list[int]]:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Launch"))
        return board.id, [c.id for c in list_columns.execute(workspace_id_of(person), board.id)]

    def test_marking_a_column_stores_it(self, client: Client, person: User) -> None:
        board_id, (_, doing, _) = self._board(person)
        client.force_login(person)

        response = client.post(f"/columns/{doing}/trigger/", {"is_trigger": "true"}, follow=True)

        assert response.redirect_chain == [(f"{board_page(board_id)}", 302)]
        assert [c.is_trigger for c in list_columns.execute(workspace_id_of(person), board_id)] == [
            False,
            True,
            False,
        ]

    def test_unmarking_clears_it(self, client: Client, person: User) -> None:
        board_id, (_, doing, _) = self._board(person)
        client.force_login(person)
        client.post(f"/columns/{doing}/trigger/", {"is_trigger": "true"})

        response = client.post(f"/columns/{doing}/trigger/", {"is_trigger": "false"})

        assert response.status_code == 302
        assert not any(
            c.is_trigger for c in list_columns.execute(workspace_id_of(person), board_id)
        )

    def test_a_column_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        other = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        _, (todo, _, _) = self._board(other)
        client.force_login(person)

        assert client.post(f"/columns/{todo}/trigger/", {"is_trigger": "true"}).status_code == 404

    def test_rejects_a_missing_value(self, client: Client, person: User) -> None:
        _, (todo, _, _) = self._board(person)
        client.force_login(person)

        assert client.post(f"/columns/{todo}/trigger/", {}).status_code == 400

    def test_the_board_shows_no_trigger_mark_or_toggle(self, client: Client, person: User) -> None:
        # K64: triggers are hidden from the app; a trigger column set before
        # (or through MCP) keeps working, unseen, until K72 decides.
        board_id, (todo, doing, _) = self._board(person)
        set_column_trigger.execute(workspace_id_of(person), doing, is_trigger=True)
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        assert "data-trigger-mark" not in html
        assert "Trigger" not in html
        for column in (todo, doing):
            assert f"/columns/{column}/trigger/" not in html
            assert f"trigger-toggle-{column}" not in html


def _board_with_task(user: User, title: str = "Call Acme") -> tuple[int, int]:
    workspace_id = workspace_id_of(user)
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    todo = list_columns.execute(workspace_id, board.id)[0]
    task = create_task.execute(
        workspace_id, todo.id, TaskData(title=title, description="Notes"), actor=a_person()
    )
    return board.id, task.id


def _without_skeleton(html: str) -> str:
    """The page minus the modal's skeleton (K89.1), a <dialog> inside an
    inert <template> that tasks/modal.js clones on a click."""
    return re.sub(r'<template id="task-modal-skeleton">.*?</template>', "", html, flags=re.S)


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskDeepLink:
    def test_shows_the_board_with_the_task_modal_open(self, client: Client, person: User) -> None:
        _, task_id = _board_with_task(person)
        client.force_login(person)

        response = client.get(card_page(task_id))

        assert response.status_code == 200
        html = response.content.decode()
        assert '<h1 class="truncate">Sales</h1>' in html
        assert f'data-task="{task_id}"' in html
        [dialog] = re.findall(r"<dialog [^>]*>", _without_skeleton(html))
        assert 'id="task-modal"' in dialog
        assert 'aria-labelledby="task-modal-key task-modal-title"' in dialog
        assert "data-open" in dialog
        assert '<span id="task-modal-key" class="task-modal-bar-key">S1</span>' in html
        assert re.search(
            r'<h2 id="task-modal-title"[^>]*><button[^>]*>Call Acme</button></h2>',
            html,
        )
        assert "<title>S1 — Call Acme · Sales · Symban</title>" in html

    def test_the_board_alone_has_no_modal(self, client: Client, person: User) -> None:
        board_id, _ = _board_with_task(person)
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        assert "<dialog" not in _without_skeleton(html)
        assert '<div id="task-modal-slot"></div>' in html

    def test_the_board_carries_the_modal_skeleton(self, client: Client, person: User) -> None:
        board_id, _ = _board_with_task(person)
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        template = re.search(r'<template id="task-modal-skeleton">(.*?)</template>', html, re.S)
        assert template is not None
        [dialog] = re.findall(r"<dialog [^>]*>", template.group(1))
        assert 'id="task-modal"' in dialog
        assert "data-skeleton" in dialog
        assert f'data-board-url="{board_page(board_id)}"' in dialog
        assert 'aria-busy="true"' in template.group(1)
        assert "Loading task…" in template.group(1)

    def test_the_skeleton_has_the_close_bar_so_close_does_not_jump(
        self, client: Client, person: User
    ) -> None:
        board_id, _ = _board_with_task(person)
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        template = re.search(r'<template id="task-modal-skeleton">(.*?)</template>', html, re.S)
        assert template is not None
        bar = re.search(
            r'<dialog [^>]*>\s*<div class="task-modal-bar"[^>]*>(.*?)</div>',
            template.group(1),
            re.S,
        )
        assert bar, "the skeleton's bar is not the dialog's first child"
        assert (
            '<span id="task-modal-key" class="task-modal-bar-key" data-skeleton-key></span>'
            in bar.group(1)
        )
        # K307: the key is in the bar only, as in the modal it stands in for.
        assert template.group(1).count("data-skeleton-key") == 1
        assert 'aria-labelledby="task-modal-key task-modal-title"' in template.group(1)
        assert re.search(
            rf'<a href="{board_page(board_id)}" data-close aria-label="Close" class="task-modal-x">\u00d7</a>',
            bar.group(1),
        )
        assert template.group(1).count("data-close") == 1

    def test_the_modal_and_its_skeleton_have_the_size_toggle_left_of_close(
        self, client: Client, person: User
    ) -> None:
        """K388: Maximize/Restore sits between the title and Close, in the modal
        and in the skeleton that stands in for it, so Close does not move. Both
        names are rendered; app.css shows the one for <html data-modal-size>
        (core/static/js/modal_size.js), so no script repaints it after a swap."""
        _, task_id = _board_with_task(person)
        client.force_login(person)

        html = client.get(card_page(task_id)).content.decode()

        template = re.search(r'<template id="task-modal-skeleton">(.*?)</template>', html, re.S)
        assert template is not None
        toggle = r'<button type="button" data-size-toggle class="task-modal-size">(.*?)</button>'
        for dialog in (template.group(1), _without_skeleton(html)):
            bar = re.search(r'<div class="task-modal-bar">(.*?)\n\s*</div>', dialog, re.S)
            assert bar, "the dialog has no close bar"
            [names] = re.findall(toggle, bar.group(1), re.S)
            assert bar.group(1).index("data-size-toggle") < bar.group(1).index("data-close")
            assert re.findall(r'data-size-when="(\w+)"', names) == ["full", "centered"]
            assert re.findall(r'<span class="sr-only">(\w+)</span>', names) == [
                "Restore",
                "Maximize",
            ]

    def test_the_skeleton_has_the_modal_size_so_opening_does_not_jump(
        self, client: Client, person: User
    ) -> None:
        """K363: the skeleton stands in for the modal, so its dialog and its
        two-column grid carry the modal's classes; a different size makes the
        dialog jump when the answer replaces it."""
        _, task_id = _board_with_task(person)
        client.force_login(person)

        html = client.get(card_page(task_id)).content.decode()

        template = re.search(r'<template id="task-modal-skeleton">(.*?)</template>', html, re.S)
        assert template is not None
        modal = _without_skeleton(html)

        def classes(part: str, pattern: str) -> list[str]:
            return [" ".join(c.split()) for c in re.findall(pattern, part, re.S)]

        dialog = r'<dialog [^>]*class="([^"]*)"'
        grid = r'<div class="(mt-5 flex flex-col[^"]*)"'
        assert classes(template.group(1), dialog) == classes(modal, dialog)
        assert len(classes(modal, dialog)) == 1
        assert classes(template.group(1), grid) == classes(modal, grid)
        assert len(classes(modal, grid)) == 1

    def test_a_task_of_another_board_redirects_to_its_own_board(
        self, client: Client, person: User
    ) -> None:
        board_id, task_id = _board_with_task(person)
        other = create_board.execute(workspace_id_of(person), BoardData(name="Dev"))
        client.force_login(person)

        response = client.get(f"/b/{other.id}/t/{task_id}/")

        assert response.status_code == 301
        assert response["Location"] == card_page(task_id)
        assert card_page(task_id).startswith(f"/b/{board_id}-sales/")

    def test_a_task_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        board_id, _ = _board_with_task(person)
        stranger = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        _, their_task = _board_with_task(stranger, title="Secret")
        client.force_login(person)

        response = client.get(f"/b/{board_id}/t/{their_task}/")

        assert response.status_code == 404
        assert b"Secret" not in response.content

    def test_remembers_the_board(self, client: Client, person: User) -> None:
        board_id, task_id = _board_with_task(person)
        client.force_login(person)
        client.get(card_page(task_id))

        assert client.get("/boards/")["Location"] == f"{board_page(board_id)}"


@pytest.mark.integration
@pytest.mark.django_db
class TestNewBoardForm:
    def test_offers_every_template_with_its_column_count_blank_first_checked(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        html = client.get("/boards/new/").content.decode()

        assert '<label for="new-board-name"' in html
        # K183: Cancel goes back to the app's home, not the site.
        assert re.search(r'<a href="/boards/" [^>]*>Cancel</a>', html)
        for value in [
            "prospecting",
            "dev",
            "marketing",
            "activities",
            "support",
            "accounts_payable",
            "recruiting",
        ]:
            assert f'name="template" value="{value}" ' in html
        assert 'name="template" value="blank" checked' in html
        assert html.count("5 columns") == 6
        assert html.count("3 columns") == 2

    def test_offers_a_card_key_prefix_field(self, client: Client, person: User) -> None:
        client.force_login(person)

        html = client.get("/boards/new/").content.decode()

        assert '<label for="new-board-key-prefix"' in html
        assert 'id="new-board-key-prefix" name="key_prefix" value="" maxlength="5"' in html

    def test_from_htmx_it_is_the_dialog_alone(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = client.get("/boards/new/", headers=HTMX)

        html = response.content.decode()
        assert '<dialog id="new-board-dialog"' in html
        assert 'aria-labelledby="new-board-title"' in html
        assert "<html" not in html


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateBoardFromTheForm:
    def test_creates_the_board_with_the_template_and_opens_it(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post("/boards/new/", {"name": " After-sales ", "template": "dev"})

        (board,) = list_boards.execute(workspace_id_of(person), within=None)
        assert response.status_code == 302
        assert response["Location"] == f"{board_page(board.id)}"
        assert board.name == "After-sales"
        columns = list_columns.execute(workspace_id_of(person), board.id)
        assert [c.name for c in columns] == [
            "Backlog",
            "In development",
            "In review",
            "QA",
            "Ready",
        ]

    def test_from_htmx_it_redirects_the_page(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = client.post("/boards/new/", {"name": "Ops", "template": "blank"}, headers=HTMX)

        (board,) = list_boards.execute(workspace_id_of(person), within=None)
        assert response.status_code == 200
        assert response["HX-Redirect"] == f"{board_page(board.id)}"

    def test_the_new_board_appears_in_the_switcher(self, client: Client, person: User) -> None:
        client.force_login(person)
        create_board.execute(workspace_id_of(person), BoardData(name="Sales"))

        response = client.post(
            "/boards/new/", {"name": "Marketing", "template": "marketing"}, follow=True
        )

        html = response.content.decode()
        assert '<h1 class="truncate">Marketing</h1>' in html
        assert '<span class="min-w-0 flex-1 truncate">Sales</span>' in html
        assert '<span class="min-w-0 flex-1 truncate">Marketing</span>' in html

    def test_a_duplicate_name_shows_an_inline_error_and_keeps_the_input(
        self, client: Client, person: User
    ) -> None:
        create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        response = client.post("/boards/new/", {"name": "sales", "template": "dev"}, headers=HTMX)

        assert response.status_code == 422
        html = response.content.decode()
        assert (
            '<p id="new-board-name-error" class="text-xs font-medium text-err" role="alert">'
            "A board with this name already exists in this workspace.</p>"
        ) in html
        assert 'aria-invalid="true"' in html
        assert 'value="sales"' in html
        assert 'name="template" value="dev" checked' in html
        # The form alone, swapped in place inside the open dialog, Cancel kept.
        assert html.lstrip().startswith('<form id="new-board-form"')
        assert "data-close-dialog" in html
        assert len(list_boards.execute(workspace_id_of(person), within=None)) == 1

    def test_without_htmx_an_error_renders_the_full_page(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post("/boards/new/", {"name": "  ", "template": "blank"})

        assert response.status_code == 422
        html = response.content.decode()
        assert "Board name is required." in html
        assert "<html" in html

    def test_creates_the_board_with_the_given_key_prefix(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        client.post("/boards/new/", {"name": "Ops", "template": "blank", "key_prefix": "sre"})

        (board,) = list_boards.execute(workspace_id_of(person), within=None)
        assert board.key_prefix == "SRE"

    def test_a_blank_key_prefix_is_the_first_letter_of_the_name(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        client.post("/boards/new/", {"name": "Ops", "template": "blank", "key_prefix": " "})

        (board,) = list_boards.execute(workspace_id_of(person), within=None)
        assert board.key_prefix == "O"

    def test_an_invalid_key_prefix_is_an_error_on_its_field(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post(
            "/boards/new/", {"name": "Ops", "template": "dev", "key_prefix": "OPS1"}, headers=HTMX
        )

        assert response.status_code == 422
        html = response.content.decode()
        assert (
            '<p id="new-board-key-prefix-error" class="text-xs font-medium text-err" role="alert">'
            "Card key prefix must be 1 to 5 letters A\u2013Z.</p>"
        ) in html
        assert 'value="OPS1"' in html
        assert 'value="Ops"' in html
        assert list_boards.execute(workspace_id_of(person), within=None) == []

    def test_an_unknown_template_is_an_error_on_the_template(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post("/boards/new/", {"name": "Ops", "template": "kanban"}, headers=HTMX)

        assert response.status_code == 422
        assert 'id="new-board-template-error"' in response.content.decode()
        assert list_boards.execute(workspace_id_of(person), within=None) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardSettings:
    """K157.1, K409.1: Settings, General, the board's name (it took over
    from "Rename board"), its watch URL and Archive."""

    def test_shows_the_name_in_a_form_that_saves(self, client: Client, person: User) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        response = client.get(f"/b/{board.id}/settings/general/")

        assert response.status_code == 200
        page = response.content.decode()
        assert "<title>General · Sales settings · Symban</title>" in page
        assert 'id="board-settings-name"' in page
        assert 'value="Sales"' in page
        assert f'action="/b/{board.id}/settings/general/"' in page
        assert re.search(r'<button type="submit"[^>]*>Save</button>', page)

    def test_renames_and_stays_on_settings(self, client: Client, person: User) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        response = client.post(f"/b/{board.id}/settings/general/", {"name": "Inside sales"})

        assert response.status_code == 302
        assert response["Location"] == f"/b/{board.id}/settings/general/"
        assert get_board.execute(workspace_id_of(person), board.id).name == "Inside sales"
        page = client.get(response["Location"]).content.decode()
        assert "Board renamed to “Inside sales”." in page

    @pytest.mark.parametrize(
        ("name", "error"),
        [
            ("dev", "A board with this name already exists in this workspace."),
            ("   ", "Board name is required."),
        ],
    )
    def test_a_taken_or_blank_name_is_an_inline_error(
        self, client: Client, person: User, name: str, error: str
    ) -> None:
        create_board.execute(workspace_id_of(person), BoardData(name="Dev"))
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        response = client.post(f"/b/{board.id}/settings/general/", {"name": name})

        assert response.status_code == 422
        page = response.content.decode()
        assert (
            f'<p id="board-settings-name-error" class="text-xs font-medium text-err" role="alert">{html.escape(error)}</p>'
            in page
        )
        assert 'aria-invalid="true"' in page
        assert get_board.execute(workspace_id_of(person), board.id).name == "Sales"

    def test_a_board_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        client.force_login(person)

        assert client.get(f"/b/{theirs.id}/settings/general/").status_code == 404
        assert client.post(f"/b/{theirs.id}/settings/general/", {"name": "Mine"}).status_code == 404
        assert get_board.execute(theirs.workspace_id, theirs.id).name == "Secret"


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardWatchUrl:
    """K284.2: Board settings shows the board's public version URL, with
    Copy and "Generate new" (confirmed in a dialog), which rotates it
    through update_board, the use case of the MCP tool."""

    @override_settings(PUBLIC_BASE_URL="https://symban.example")
    def test_settings_shows_the_url_with_copy_and_generate_new(
        self, client: Client, person: User
    ) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        page = client.get(f"/b/{board.id}/settings/general/").content.decode()

        key = get_watch_key.execute(workspace_id_of(person), board.id)
        url = f"https://symban.example/b/{board.id}/version/{key}"
        assert re.search(rf'<input id="board-watch-url"[^>]*value="{re.escape(url)}"', page)
        assert '<button type="button" data-copy="board-watch-url"' in page
        assert 'id="board-watch-url-copy-status"' in page
        assert 'commandfor="confirm-rotate-watch-url"' in page
        assert f'action="/b/{board.id}/settings/watch-url/"' in page
        assert "agents/copy.js" in page

    def test_generate_new_replaces_the_url_and_the_old_one_is_404(
        self, client: Client, person: User
    ) -> None:
        workspace_id = workspace_id_of(person)
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        old = get_watch_key.execute(workspace_id, board.id)
        caches["ratelimit"].clear()
        client.force_login(person)

        response = client.post(f"/b/{board.id}/settings/watch-url/")

        new = get_watch_key.execute(workspace_id, board.id)
        assert response.status_code == 302
        assert response["Location"] == f"/b/{board.id}/settings/general/#watch-url"
        assert new != old
        assert client.get(f"/b/{board.id}/version/{old}").status_code == 404
        assert client.get(f"/b/{board.id}/version/{new}").status_code == 200
        page = client.get(f"/b/{board.id}/settings/general/").content.decode()
        assert "New watch URL generated. The old one no longer works." in page

    def test_an_archived_board_shows_no_url(self, client: Client, person: User) -> None:
        workspace_id = workspace_id_of(person)
        create_board.execute(workspace_id, BoardData(name="Ops"))
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        update_board.execute(workspace_id, board.id, archived=True, actor=a_person())
        client.force_login(person)

        page = client.get(f"/b/{board.id}/settings/general/").content.decode()

        assert 'id="board-watch-url"' not in page
        assert 'commandfor="confirm-rotate-watch-url"' not in page

    def test_an_archived_board_is_not_rotated(self, client: Client, person: User) -> None:
        workspace_id = workspace_id_of(person)
        create_board.execute(workspace_id, BoardData(name="Ops"))
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        key = get_watch_key.execute(workspace_id, board.id)
        update_board.execute(workspace_id, board.id, archived=True, actor=a_person())
        client.force_login(person)

        response = client.post(f"/b/{board.id}/settings/watch-url/", follow=True)

        assert "This board is archived. Unarchive it first." in response.content.decode()
        assert get_watch_key.execute(workspace_id, board.id) == key

    def test_a_board_of_another_workspace_is_404_and_keeps_its_key(
        self, client: Client, person: User
    ) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        key = get_watch_key.execute(theirs.workspace_id, theirs.id)
        client.force_login(person)

        assert client.post(f"/b/{theirs.id}/settings/watch-url/").status_code == 404
        assert get_watch_key.execute(theirs.workspace_id, theirs.id) == key

    def test_signed_out_rotates_nothing(self, client: Client) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))
        key = get_watch_key.execute(board.workspace_id, board.id)

        response = client.post(f"/b/{board.id}/settings/watch-url/")

        assert response.status_code == 302
        assert "/login/" in response["Location"] or "/signin" in response["Location"]
        assert get_watch_key.execute(board.workspace_id, board.id) == key

    def test_only_post(self, client: Client, person: User) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        assert client.get(f"/b/{board.id}/settings/watch-url/").status_code == 405


@pytest.mark.integration
@pytest.mark.django_db
class TestNewBoardEntryPoints:
    def test_the_switcher_opens_the_new_board_dialog(self, client: Client, person: User) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        html = client.get(board_page(board.id)).content.decode()

        assert '<a href="/boards/new/" hx-get="/boards/new/"' in html
        assert "Rename board" not in html

    def test_the_switcher_footer_leads_to_the_boards_area_only(
        self, client: Client, person: User
    ) -> None:
        # K403.2 (request 469, default 1): "+ New board" and "Manage boards";
        # Access, Board settings and "Archived boards (n)" left for the area.
        # The board's access stays one click away on its top badge.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        old = create_board.execute(workspace_id_of(person), BoardData(name="Old"))
        update_board.execute(workspace_id_of(person), old.id, archived=True, actor=a_person())
        client.force_login(person)

        html = client.get(board_page(board.id)).content.decode()

        switcher = html[
            html.index("data-switcher") : html.index("</details>", html.index("data-switcher"))
        ]
        assert re.search(r'<a href="/settings/boards/"[^>]*>Manage boards</a>', switcher)
        assert ">Board settings</a>" not in switcher
        assert ">Access</a>" not in switcher
        assert "Archived boards" not in switcher
        assert f'<a href="/b/{board.id}/settings/access/" aria-label="Access:' in html

    def test_the_empty_home_offers_to_make_a_board(self, client: Client, person: User) -> None:
        # K189.3: a workspace without boards lands on the welcome, whose way
        # out without an AI app makes a board.
        client.force_login(person)

        html = client.get("/boards/", follow=True).content.decode()

        assert '<a href="/boards/welcome/board/"' in html


@pytest.mark.integration
class TestKeepItRunning:
    def test_shows_the_request_for_the_ai_with_the_real_ids(
        self, client: Client, person: User
    ) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        coordinator = AgentFactory.create(board_id=board.id, name="Coordinator")
        client.force_login(person)

        page = client.get(f"/b/{board.id}/keep-running/").content.decode()
        request = re.search(
            r'<textarea id="keep-running-request"[^>]*>(.*?)</textarea>', page, re.S
        )

        assert request is not None
        assert (
            html.unescape(request.group(1))
            == keep_it_running.execute(workspace_id_of(person), board.id).text
        )
        assert f"Coordinator (id {coordinator.id})" in html.unescape(request.group(1))
        assert 'data-copy="keep-running-request"' in page

    def test_without_an_instruction_it_says_the_message_is_the_default(
        self, client: Client, person: User
    ) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        page = client.get(f"/b/{board.id}/keep-running/").content.decode()

        assert "Default message." in page
        assert f'<a href="/b/{board.id}/settings/keep-running/"' in page
        assert ">Add an instruction for this board</a>" in page

    def test_with_an_instruction_the_message_ends_with_it_and_says_so(
        self, client: Client, person: User
    ) -> None:
        # K438: the board's instruction is added to the default.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        update_playbook.execute(
            board.workspace_id,
            "Restart the session every day.",
            actor=Actor.person(person.pk),
            board_id=board.id,
            document=Document.KEEP_RUNNING,
        )
        client.force_login(person)

        page = client.get(f"/b/{board.id}/keep-running/").content.decode()
        request = re.search(
            r'<textarea id="keep-running-request"[^>]*>(.*?)</textarea>', page, re.S
        )

        assert request is not None
        assert html.unescape(request.group(1)).endswith("it wins):\nRestart the session every day.")
        assert "Default message + this board's instruction (version 1)." in page
        assert ">Edit the board's instruction</a>" in page

    def test_the_board_menu_links_to_it(self, client: Client, person: User) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        page = client.get(board_page(board.id)).content.decode()

        assert f'href="/b/{board.id}/keep-running/"' in page

    def test_a_board_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        client.force_login(person)

        assert client.get(f"/b/{theirs.id}/keep-running/").status_code == 404

    def test_with_htmx_it_is_the_dialog_alone(self, client: Client, person: User) -> None:
        # K196: the board's links load it into a modal over the board.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        response = client.get(f"/b/{board.id}/keep-running/", headers={"HX-Request": "true"})
        fragment = response.content.decode()
        request = re.search(
            r'<textarea id="keep-running-request"[^>]*>(.*?)</textarea>', fragment, re.S
        )

        assert response.status_code == 200
        assert fragment.lstrip().startswith('<dialog id="keep-running-dialog"')
        assert "<html" not in fragment
        assert 'aria-labelledby="keep-running-title"' in fragment
        assert request is not None
        assert (
            html.unescape(request.group(1))
            == keep_it_running.execute(workspace_id_of(person), board.id).text
        )
        assert 'data-copy="keep-running-request"' in fragment
        assert '<span id="keep-running-request-copy-status"' in fragment
        assert 'aria-label="Close"' in fragment
        assert "HX-Request" in response["Vary"]

    def test_without_htmx_it_stays_a_page(self, client: Client, person: User) -> None:
        # A direct link, a new tab or no JS: the page, with its way back.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        page = client.get(f"/b/{board.id}/keep-running/").content.decode()

        assert "<html" in page
        assert "<dialog" not in page
        assert (
            '<h1 class="text-xl font-semibold tracking-[-0.02em] text-text">Keep it running</h1>'
            in page
        )
        assert f'href="{board_page(board.id)}"' in page and ">Back to board</a>" in page

    def test_its_copy_names_no_feature_of_one_ai_app(self, client: Client, person: User) -> None:
        # K198: plain words that hold for any AI app, in the page and the modal.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)
        url = f"/b/{board.id}/keep-running/"

        page = client.get(url).content.decode()
        section = page[page.index("<section") : page.index("</section>")]
        modal = client.get(url, headers={"HX-Request": "true"}).content.decode()

        for copy in (section, modal):
            assert "Paste this message in your AI app. It will check Sales for you." in copy
            for term in ("claude", "/schedule", "/loop", "routine", "connector", "subagent"):
                assert term not in copy.lower(), term

    def test_it_is_one_sentence_and_one_button_with_the_message_tucked_away(
        self, client: Client, person: User
    ) -> None:
        # K202 (Design version B): one sentence, a full-width "Copy message"
        # button, the message under "See message"; no long intro, no visible
        # label and no "Waiting on you" footer. Same in the page and the modal.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)
        url = f"/b/{board.id}/keep-running/"

        page = client.get(url).content.decode()
        section = page[page.index("<section") : page.index("</section>")]
        modal = client.get(url, headers={"HX-Request": "true"}).content.decode()

        for copy in (section, modal):
            button = re.search(
                r'<button type="button" data-copy="keep-running-request"[^>]*>', copy
            )
            assert button is not None
            assert "w-full" in button.group(0)
            assert f"{button.group(0)}Copy message</button>" in copy
            disclosure = re.search(
                r"<details[^>]*>\s*<summary[^>]*>See message</summary>(.*?)</details>", copy, re.S
            )
            assert disclosure is not None
            assert (
                '<textarea id="keep-running-request" readonly aria-label="Message for your AI"'
                in disclosure.group(1)
            )
            assert (
                copy.index("Copy message")
                < copy.index("See message")
                < copy.index("No AI connected yet?")
            )
            for gone in ("Waiting on you", "only moves when your AI checks it", "<label"):
                assert gone not in copy, gone

    def test_only_the_agents_chip_opens_it_in_a_modal(self, client: Client, person: User) -> None:
        # K336: the link left the board menu; the agents chip is the way.
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        page = client.get(board_page(board.id)).content.decode()
        url = f"/b/{board.id}/keep-running/"

        assert page.count(f'hx-get="{url}"') == 1
        assert 'data-return-focus="#agents-chip-button"' in page
        assert 'data-return-focus="[data-switcher] > summary"' not in page
        assert '<div id="keep-running-slot"></div>' in page
        assert "agents/copy.js" in page and "boards/keep_running.js" in page


def _columns(user: User, board_id: int) -> list[tuple[str, int]]:
    return [(c.name, c.position) for c in list_columns.execute(workspace_id_of(user), board_id)]


def _ids(user: User, board_id: int) -> list[int]:
    return [c.id for c in list_columns.execute(workspace_id_of(user), board_id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestColumnEditing:
    def _board(self, user: User) -> int:
        return create_board.execute(workspace_id_of(user), BoardData(name="Dev")).id

    def test_the_board_offers_the_column_controls(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        todo, doing, done = _ids(person, board_id)
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        assert 'aria-label="Column actions: Doing"' in html
        assert f'action="/columns/{doing}/rename/"' in html
        assert f'action="/b/{board_id}/columns/"' in html
        # Move buttons post the whole order; none past either end.
        assert f'name="column_ids" value="{doing},{todo},{done}"' in html
        assert f'name="column_ids" value="{todo},{done},{doing}"' in html
        assert html.count("Move left") == 2
        assert html.count("Move right") == 2
        assert f'data-column-handle="{doing}"' in html

    def test_adds_a_column_at_the_end(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        client.force_login(person)

        response = client.post(f"/b/{board_id}/columns/", {"name": "QA"}, follow=True)

        assert response.redirect_chain == [(f"{board_page(board_id)}", 302)]
        assert _columns(person, board_id)[-1] == ("QA", 3)
        assert "Column “QA” added." in response.content.decode()

    def test_a_blank_name_is_flashed_and_adds_nothing(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        client.force_login(person)

        response = client.post(f"/b/{board_id}/columns/", {"name": " "}, follow=True)

        assert "Column name is required." in response.content.decode()
        assert len(_columns(person, board_id)) == 3

    def test_renames_a_column(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        doing = _ids(person, board_id)[1]
        client.force_login(person)

        response = client.post(f"/columns/{doing}/rename/", {"name": "In review"}, follow=True)

        assert response.redirect_chain == [(f"{board_page(board_id)}", 302)]
        assert _columns(person, board_id)[1] == ("In review", 1)

    def test_reorders_the_columns(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        todo, doing, done = _ids(person, board_id)
        client.force_login(person)

        response = client.post(
            f"/b/{board_id}/columns/order/", {"column_ids": f"{done},{todo},{doing}"}, follow=True
        )

        assert response.redirect_chain == [(f"{board_page(board_id)}", 302)]
        assert _columns(person, board_id) == [("Done", 0), ("To do", 1), ("Doing", 2)]
        # The order persists across a reload.
        html = client.get(board_page(board_id)).content.decode()
        assert html.index(f'data-column="{done}"') < html.index(f'data-column="{todo}"')

    def test_a_partial_order_is_flashed(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        todo, doing, _ = _ids(person, board_id)
        client.force_login(person)

        response = client.post(
            f"/b/{board_id}/columns/order/", {"column_ids": f"{doing},{todo}"}, follow=True
        )

        assert "exactly once" in response.content.decode()

    def test_a_malformed_order_is_400(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        client.force_login(person)

        assert (
            client.post(f"/b/{board_id}/columns/order/", {"column_ids": "a,b"}).status_code == 400
        )

    def test_removes_an_empty_column(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        todo = _ids(person, board_id)[0]
        client.force_login(person)

        response = client.post(f"/columns/{todo}/remove/", follow=True)

        assert response.redirect_chain == [(f"{board_page(board_id)}", 302)]
        assert _columns(person, board_id) == [("Doing", 0), ("Done", 1)]
        assert "Column “To do” removed." in response.content.decode()

    def test_a_column_with_tasks_asks_where_they_go(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        _, doing, done = _ids(person, board_id)
        create_task.execute(workspace_id_of(person), doing, TaskData(title="A"), actor=a_person())
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        assert f'<label for="remove-target-{doing}"' in html
        assert "Move its 1 task to" in html
        assert f'<option value="{done}">Done</option>' in html

    def test_an_empty_column_integrations_send_tasks_to_asks_where_they_go(
        self, client: Client, person: User
    ) -> None:
        # K134.1 review: without the picker, remove_column refuses with
        # ColumnHasIntegrations and the menu offers no way out.
        board_id = self._board(person)
        todo, doing, _ = _ids(person, board_id)
        create_integration.execute(
            workspace_id_of(person), todo, "Sentry", "generic_json", actor=a_person()
        )
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        assert f'<label for="remove-target-{todo}"' in html
        assert "Send its 1 integration to" in html
        assert f'<option value="{doing}">Doing</option>' in html

    def test_removing_moves_tasks_and_integrations_to_the_target(
        self, client: Client, person: User
    ) -> None:
        board_id = self._board(person)
        todo, doing, _ = _ids(person, board_id)
        workspace_id = workspace_id_of(person)
        create_task.execute(workspace_id, todo, TaskData(title="A"), actor=a_person())
        create_integration.execute(workspace_id, todo, "Sentry", "generic_json", actor=a_person())
        client.force_login(person)

        assert (
            "Move its 1 task and 1 integration to"
            in client.get(board_page(board_id)).content.decode()
        )
        client.post(f"/columns/{todo}/remove/", {"target_column_id": str(doing)})

        assert list_integrations.execute(workspace_id, board_id, within=None)[0].column_id == doing

    def test_removing_moves_the_tasks_to_the_target(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        _, doing, done = _ids(person, board_id)
        create_task.execute(workspace_id_of(person), doing, TaskData(title="A"), actor=a_person())
        client.force_login(person)

        response = client.post(
            f"/columns/{doing}/remove/", {"target_column_id": str(done)}, follow=True
        )

        assert _columns(person, board_id) == [("To do", 0), ("Done", 1)]
        assert "Column “Doing” removed; 1 task moved to “Done”." in response.content.decode()

    def test_removing_a_column_with_tasks_without_target_is_flashed(
        self, client: Client, person: User
    ) -> None:
        board_id = self._board(person)
        doing = _ids(person, board_id)[1]
        create_task.execute(workspace_id_of(person), doing, TaskData(title="A"), actor=a_person())
        client.force_login(person)

        response = client.post(f"/columns/{doing}/remove/", follow=True)

        assert "This column has 1 task(s)" in response.content.decode()
        assert len(_columns(person, board_id)) == 3

    def test_the_last_column_cannot_be_removed(self, client: Client, person: User) -> None:
        board_id = self._board(person)
        todo, doing, done = _ids(person, board_id)
        client.force_login(person)
        client.post(f"/columns/{todo}/remove/")
        client.post(f"/columns/{doing}/remove/")

        html = client.get(board_page(board_id)).content.decode()

        assert f'action="/columns/{done}/remove/"' not in html
        assert "A board needs at least one column." in html

    @pytest.mark.parametrize("action", ["rename", "remove"])
    def test_a_column_of_another_workspace_is_404(
        self, client: Client, person: User, action: str
    ) -> None:
        stranger = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        theirs = _ids(stranger, self._board(stranger))[0]
        client.force_login(person)

        assert client.post(f"/columns/{theirs}/{action}/", {"name": "Mine"}).status_code == 404

    @pytest.mark.parametrize("path", ["columns/", "columns/order/"])
    def test_a_board_of_another_workspace_is_404(
        self, client: Client, person: User, path: str
    ) -> None:
        stranger = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        board_id = self._board(stranger)
        client.force_login(person)

        response = client.post(f"/b/{board_id}/{path}", {"name": "X", "column_ids": "1"})

        assert response.status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestChangesReachTheWorkspaceWebhook:
    """The board views publish as the signed-in person (K31.5.2): the
    same use cases as the MCP tools, so the manager hears the same event
    whichever side made the change."""

    def test_each_board_change_names_the_person(self, client: Client, person: User) -> None:
        workspace_id = workspace_id_of(person)
        WorkspaceWebhookFactory.create(workspace_id=workspace_id, enabled=True)
        board = create_board.execute(workspace_id, BoardData(name="Launch"))
        todo, doing, done = (c.id for c in list_columns.execute(workspace_id, board.id))
        WebhookDelivery.objects.all().delete()
        client.force_login(person)

        client.post("/boards/new/", {"name": "Roadmap", "template": "blank"})
        client.post(f"/b/{board.id}/settings/general/", {"name": "Launch v2"})
        client.post(f"/b/{board.id}/columns/order/", {"column_ids": f"{doing},{todo},{done}"})
        client.post(f"/b/{board.id}/columns/", {"name": "QA"})
        client.post(f"/columns/{todo}/rename/", {"name": "Backlog"})
        client.post(f"/columns/{doing}/trigger/", {"is_trigger": "true"})

        me = {"kind": "person", "id": person.pk, "name": person.username}
        rows = WebhookDelivery.objects.order_by("pk")
        assert [(row.event, row.payload["actor"]) for row in rows] == [
            ("board.created", me),
            ("board.renamed", me),
            ("board.columns_reordered", me),
            ("column.added", me),
            ("column.renamed", me),
            ("column.trigger_changed", me),
        ]


def announcement(response: "_MonkeyPatchedWSGIResponse") -> str | None:
    """The live region's text a /live answer carries (K39), unescaped;
    None when the answer has no announcement element."""
    found = re.search(r"<p hidden data-live-announcement>(.*?)</p>", response.content.decode())
    return html.unescape(found[1]) if found else None


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardLive:
    """GET /b/<id>/live?v=&since= (K38): what the open board polls."""

    @staticmethod
    def board_with_a_task(person: User) -> tuple[int, int]:
        workspace_id = workspace_id_of(person)
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        column = list_columns.execute(workspace_id, board.id)[0]
        create_task.execute(workspace_id, column.id, TaskData(title="Call Acme"), actor=a_person())
        return board.id, column.id

    def test_an_unchanged_board_is_204_with_its_version(self, client: Client, person: User) -> None:
        board_id, _ = self.board_with_a_task(person)
        client.force_login(person)
        version = client.get(f"/b/{board_id}/live/")["X-Board-Version"]

        response = client.get(f"/b/{board_id}/live/", {"v": version})

        assert response.status_code == 204
        assert response.content == b""
        assert response["X-Board-Version"] == version

    def test_a_changed_board_is_200_with_its_content_and_the_waiting_counter(
        self, client: Client, person: User
    ) -> None:
        board_id, _ = self.board_with_a_task(person)
        client.force_login(person)

        response = client.get(f"/b/{board_id}/live/", {"v": "stale"})

        assert response.status_code == 200
        html = response.content.decode()
        assert html.lstrip().startswith('<div id="board-content"')
        assert "Call Acme" in html
        assert 'id="waiting-pill" hx-swap-oob="true"' in html
        assert 'id="waiting-list" hx-swap-oob="true"' in html
        assert "<header" not in html

    def test_an_agents_change_through_mcp_shows_up(self, client: Client, person: User) -> None:
        board_id, column_id = self.board_with_a_task(person)
        agent = AgentFactory.create(workspace_id=workspace_id_of(person))
        client.force_login(person)
        before = client.get(f"/b/{board_id}/live/")
        create_task_tool.TOOL.handler(
            agent, {"column_id": column_id, "title": "Agent's task", "event_id": "t1"}
        )

        response = client.get(
            f"/b/{board_id}/live/",
            {"v": before["X-Board-Version"], "since": before["X-Board-Cursor"]},
        )

        assert response.status_code == 200
        assert "Agent&#x27;s task" in response.content.decode()
        # K320: the workspace's first agent write also reads out the setup
        # banner's done note.
        assert announcement(response) == (
            f"{agent.name} created S2 “Agent's task” in To do. Your AI wrote its first card: S2."
        )

    def test_announces_only_what_others_did_on_this_board(
        self, client: Client, person: User
    ) -> None:
        board_id, column_id = self.board_with_a_task(person)
        workspace_id = workspace_id_of(person)
        client.force_login(person)
        cursor = client.get(f"/b/{board_id}/live/")["X-Board-Cursor"]
        create_task.execute(
            workspace_id, column_id, TaskData(title="Mine"), actor=Actor.person(person.id)
        )
        other = UserFactory.create(first_name="Ana", last_name="Lima")
        create_task.execute(
            workspace_id, column_id, TaskData(title="Theirs"), actor=Actor.person(other.id)
        )
        elsewhere = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        self.board_with_a_task(elsewhere)

        response = client.get(f"/b/{board_id}/live/", {"since": cursor})

        assert announcement(response) == "Ana Lima created S3 “Theirs” in To do."

    def test_three_changes_by_others_name_two_and_count_the_third(
        self, client: Client, person: User
    ) -> None:
        board_id, column_id = self.board_with_a_task(person)
        ana = Actor.person(UserFactory.create(first_name="Ana", last_name="Lima").pk)
        client.force_login(person)
        cursor = client.get(f"/b/{board_id}/live/")["X-Board-Cursor"]
        for title in ("One", "Two", "Three"):
            create_task.execute(
                workspace_id_of(person), column_id, TaskData(title=title), actor=ana
            )

        response = client.get(f"/b/{board_id}/live/", {"since": cursor})

        assert announcement(response) == (
            "Ana Lima created S2 “One” in To do. Ana Lima created S3 “Two” in To do. "
            "And 1 more change."
        )

    def test_only_my_own_changes_announce_nothing(self, client: Client, person: User) -> None:
        board_id, column_id = self.board_with_a_task(person)
        client.force_login(person)
        cursor = client.get(f"/b/{board_id}/live/")["X-Board-Cursor"]
        create_task.execute(
            workspace_id_of(person),
            column_id,
            TaskData(title="Mine"),
            actor=Actor.person(person.id),
        )

        response = client.get(f"/b/{board_id}/live/", {"v": "stale", "since": cursor})

        assert (response.status_code, announcement(response)) == (200, "")

    def test_names_the_cards_others_changed_since_the_last_look(
        self, client: Client, person: User
    ) -> None:
        board_id, column_id = self.board_with_a_task(person)
        workspace_id = workspace_id_of(person)
        client.force_login(person)
        cursor = client.get(f"/b/{board_id}/live/")["X-Board-Cursor"]
        mine = create_task.execute(
            workspace_id, column_id, TaskData(title="Mine"), actor=Actor.person(person.id)
        )
        theirs = create_task.execute(
            workspace_id, column_id, TaskData(title="Theirs"), actor=a_person()
        )
        moved = create_task.execute(
            workspace_id, column_id, TaskData(title="Moved"), actor=a_person()
        )
        done = list_columns.execute(workspace_id, board_id)[-1].id
        move_task.execute(workspace_id, mine.id, done, actor=a_person())

        response = client.get(f"/b/{board_id}/live/", {"since": cursor, "seen": cursor})

        assert response["X-Board-Changed-Tasks"] == f"{theirs.id},{moved.id},{mine.id}"

    def test_my_own_changes_name_no_card(self, client: Client, person: User) -> None:
        board_id, column_id = self.board_with_a_task(person)
        client.force_login(person)
        cursor = client.get(f"/b/{board_id}/live/")["X-Board-Cursor"]
        create_task.execute(
            workspace_id_of(person),
            column_id,
            TaskData(title="Mine"),
            actor=Actor.person(person.id),
        )

        response = client.get(f"/b/{board_id}/live/", {"since": cursor, "seen": cursor})

        assert (response.status_code, response["X-Board-Changed-Tasks"]) == (200, "")

    def test_a_bad_last_look_is_400(self, client: Client, person: User) -> None:
        board_id, _ = self.board_with_a_task(person)
        client.force_login(person)

        assert client.get(f"/b/{board_id}/live/", {"seen": "x"}).status_code == 400

    def test_a_board_of_another_workspace_is_404_without_a_body(
        self, client: Client, person: User
    ) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret"))
        client.force_login(person)

        # As live.js polls (HX-Request): a page load gets the 404 page.
        response = client.get(f"/b/{theirs.id}/live/", headers=HTMX)

        assert (response.status_code, response.content) == (404, b"")

    def test_a_bad_cursor_is_400(self, client: Client, person: User) -> None:
        board_id, _ = self.board_with_a_task(person)
        client.force_login(person)

        assert client.get(f"/b/{board_id}/live/", {"since": "-1"}).status_code == 400

    def test_does_not_use_up_a_flash_meant_for_the_next_page(
        self, client: Client, person: User
    ) -> None:
        board_id, column_id = self.board_with_a_task(person)
        client.force_login(person)
        client.post(f"/c/{column_id}/tasks/", {"title": ""})  # no htmx: the error is flashed

        client.get(f"/b/{board_id}/live/")

        assert "Task title is required." in client.get(board_page(board_id)).content.decode()

    def test_anonymous_is_sent_to_login(self, client: Client) -> None:
        response = client.get("/b/1/live/")

        assert response.status_code == 302
        assert response["Location"] == "/login/?next=/b/1/live/"

    def test_polling_another_board_does_not_change_the_one_home_reopens(
        self, client: Client, person: User
    ) -> None:
        sales, _ = self.board_with_a_task(person)
        dev = create_board.execute(workspace_id_of(person), BoardData(name="Dev")).id
        client.force_login(person)
        client.get(board_page(sales))

        client.get(f"/b/{dev}/live/")

        assert client.get("/boards/")["Location"] == f"{board_page(sales)}"

    def test_the_page_starts_the_poll_at_its_own_version(
        self, client: Client, person: User
    ) -> None:
        board_id, _ = self.board_with_a_task(person)
        client.force_login(person)
        html = client.get(board_page(board_id)).content.decode()
        main = re.search(r'<main id="board" [^>]*>', html)
        assert main is not None
        url = re.search(r'data-live-url="([^"]+)"', main[0])
        version = re.search(r'data-live-version="([0-9a-f]+)"', main[0])
        cursor = re.search(r'data-live-cursor="(\d+)"', main[0])
        assert url and version and cursor

        response = client.get(url[1], {"v": version[1], "since": cursor[1]})

        assert response.status_code == 204

    def test_the_page_names_its_socket_only_with_a_channel_layer(
        self, client: Client, person: User
    ) -> None:
        board_id, _ = self.board_with_a_task(person)
        client.force_login(person)

        with_layer = client.get(board_page(board_id)).content.decode()
        with override_settings(CHANNEL_LAYERS={}):
            without = client.get(board_page(board_id)).content.decode()

        assert f'data-live-socket="/ws/b/{board_id}/"' in with_layer
        assert "data-live-socket" not in without

    def test_controls_without_an_id_carry_a_key_the_poll_refocuses(
        self, client: Client, person: User
    ) -> None:
        board_id, column_id = self.board_with_a_task(person)
        workspace_id = workspace_id_of(person)
        agent = AgentFactory.create(workspace_id=workspace_id)
        task = create_task.execute(workspace_id, column_id, TaskData(title="Ask"), actor=a_person())
        asked = request_approval.execute(
            Actor.agent(agent.id), workspace_id, task.id, "Ok?", None, "e1"
        )
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        for key in (
            f"add-task-{column_id}",
            "archived",
            f"approve-{asked.pk}",
            f"details-{task.id}",
        ):
            assert html.count(f'data-live-key="{key}"') == 1, key


# The key before a card's title (K68): mono, --text-3, 11.5px, weight 600; the
# margin plus the space make the 6px gap and keep "K1 Title" for screen readers.
KEY_CLASSES = "mr-0.5 font-mono text-[11.5px] font-semibold text-text-3"


def _family(person: User, *columns_of_subtasks: int) -> tuple[int, int, list[int]]:
    """A board "Dev" with "Subtasks" (key D1) in its first column and one
    subtask per entry (D1.1, D1.2...), in the column of that index (-1:
    the last). Returns (board id, parent id, subtask ids)."""
    workspace_id = workspace_id_of(person)
    (board_id,) = create_boards(person, "Dev")
    columns = list_columns.execute(workspace_id, board_id)
    actor = Actor.person(person.id)
    parent = create_task.execute(
        workspace_id, columns[0].id, TaskData(title="Subtasks"), actor=actor
    )
    ids = [
        create_task.execute(
            workspace_id,
            columns[index].id,
            TaskData(title=f"Part {n}"),
            actor=actor,
            parent_id=parent.id,
        ).id
        for n, index in enumerate(columns_of_subtasks, start=1)
    ]
    return board_id, parent.id, ids


def _board_html(client: Client, person: User, board_id: int) -> str:
    client.force_login(person)
    return client.get(board_page(board_id)).content.decode()


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtasksOnTheBoard:
    def test_an_active_subtask_shows_a_chip_that_opens_its_parent(
        self, client: Client, person: User
    ) -> None:
        board_id, parent_id, (child,) = _family(person, 1)

        card = _card_html(_board_html(client, person, board_id), child)

        assert 'aria-label="Subtask of D1 · Subtasks"' in card
        assert f'hx-get="/t/{parent_id}/"' in card
        assert '<span class="truncate">D1 · Subtasks</span>' in card

    def test_a_card_shows_its_key_before_the_title(self, client: Client, person: User) -> None:
        board_id, parent_id, (child,) = _family(person, 1)

        html = _board_html(client, person, board_id)

        assert (
            '<h3 class="m-0 text-[13.5px] font-semibold [overflow-wrap:anywhere]">'
            f'<span class="{KEY_CLASSES}">D1.1</span> '
        ) in _card_html(html, child)
        assert f'>D1</span> <a href="/t/{parent_id}/"' in _card_html(html, parent_id)

    def test_a_title_that_starts_with_the_key_shows_it_once(
        self, client: Client, person: User
    ) -> None:
        (board_id,) = create_boards(person, "Kanban IA")
        todo = list_columns.execute(workspace_id_of(person), board_id)[0]
        task = create_task.execute(
            workspace_id_of(person),
            todo.id,
            TaskData(title="K1 — List changes"),
            actor=Actor.person(person.id),
        )

        card = _card_html(_board_html(client, person, board_id), task.id)

        assert card.count("K1") == 1
        assert 'class="card-link rounded-sm hover:underline">List changes</a>' in card

    def test_a_done_subtask_leaves_the_last_column_and_the_note_says_so(
        self, client: Client, person: User
    ) -> None:
        board_id, _, (doing, done) = _family(person, 1, -1)
        columns = list_columns.execute(workspace_id_of(person), board_id)

        html = _board_html(client, person, board_id)

        assert f'data-task="{done}"' not in html
        assert f'<li hidden data-folded="{done}"></li>' in html
        last = columns[-1].id
        assert (
            f'<span id="count-{last}" class="font-medium text-text-3" aria-label="0 tasks">0</span>'
            in html
        )
        assert "1 done subtask is grouped under its parent card." in html
        assert f'data-task="{doing}"' in html

    def test_the_parent_shows_its_progress_and_lists_its_subtasks(
        self, client: Client, person: User
    ) -> None:
        board_id, parent_id, (doing, done) = _family(person, 1, -1)

        card = _card_html(_board_html(client, person, board_id), parent_id)

        assert "Subtasks: 1 of 2 done. Show subtasks." in card
        assert 'aria-expanded="false"' in card
        assert f'aria-controls="subtasks-{parent_id}"' in card
        assert card.count('data-segment="done"') == 1
        assert card.count('data-segment="pending"') == 1
        rows = re.findall(r'href="/t/(\d+)/"[^>]*data-subtask-row', card)
        assert rows == [str(doing), str(done)]
        assert "Show all" not in card
        assert "All subtasks done" not in card

    def test_more_than_five_subtasks_list_five_and_show_all(
        self, client: Client, person: User
    ) -> None:
        board_id, parent_id, _ = _family(person, *([1] * 6), -1, -1)

        card = _card_html(_board_html(client, person, board_id), parent_id)

        assert len(re.findall(r"data-subtask-row", card)) == 5
        assert "2 done · 1 more not done" in card
        assert 'aria-label="Show all 8 subtasks of D1"' in card

    def test_more_than_ten_subtasks_get_a_continuous_bar(
        self, client: Client, person: User
    ) -> None:
        board_id, parent_id, _ = _family(person, *([1] * 8), *([-1] * 3))

        card = _card_html(_board_html(client, person, board_id), parent_id)

        assert "data-segment=" not in card
        assert 'data-bar-done style="width: 27.27%"' in card

    def test_all_subtasks_done_offers_moving_the_parent_to_the_last_column(
        self, client: Client, person: User
    ) -> None:
        board_id, parent_id, _ = _family(person, -1, -1)
        last = list_columns.execute(workspace_id_of(person), board_id)[-1]

        card = _card_html(_board_html(client, person, board_id), parent_id)

        assert "All subtasks done" in card
        assert f'action="/t/{parent_id}/move/"' in card
        assert f'name="column_id" value="{last.id}"' in card
        assert 'name="position" value="0"' in card
        assert f">Move to {last.name}</button>" in card

    def test_a_task_without_subtasks_has_no_progress(self, client: Client, person: User) -> None:
        board_id, task_id = _board_with_task(person)

        card = _card_html(_board_html(client, person, board_id), task_id)

        assert "Subtasks:" not in card
        assert "Subtask of" not in card


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtaskWithItsParentArchived:
    def test_a_done_subtask_restored_alone_stays_a_card_on_the_board(
        self, client: Client, person: User
    ) -> None:
        board_id, parent_id, (done,) = _family(person, -1)
        workspace_id = workspace_id_of(person)
        archive_task.execute(workspace_id, parent_id, actor=Actor.person(person.id))
        unarchive_task.execute(workspace_id, done, actor=Actor.person(person.id))

        html = _board_html(client, person, board_id)

        assert f'data-folded="{done}"' not in html
        assert f'data-task="{done}"' in html
        assert "grouped under" not in html


def _hidden_note(html: str, column_id: int) -> str | None:
    """The "↳ N subtasks hidden" note of one column (K82), None without it."""
    section = html.split(f'data-column="{column_id}"', 1)[1].split("</section>", 1)[0]
    found = re.search(r"<p [^>]*data-hidden-note>.*?<span>([^<]*)</span></p>", section, re.S)
    return found.group(1) if found else None


@pytest.mark.integration
@pytest.mark.django_db
class TestHideSubtasks:
    """K82: "Hide subtasks" (?subtasks=hide), in the one Filter menu since K160."""

    def test_off_the_board_is_as_before_and_the_menu_offers_hiding(
        self, client: Client, person: User
    ) -> None:
        board_id, _, (child,) = _family(person, 1)

        html = _board_html(client, person, board_id)

        assert f'data-task="{child}"' in html
        assert "data-hidden-subtask" not in html
        assert 'id="filter-chip-subtasks"' not in html
        assert "data-hidden-note" not in html
        assert 'aria-label="Filter cards"' in html
        item = re.search(r'<input [^>]*id="filter-subtasks"[^>]*>', html)
        assert item is not None
        assert f'hx-get="{board_page(board_id)}?subtasks=hide"' in item.group(0)
        assert " checked" not in item.group(0)
        assert f'data-live-url="/b/{board_id}/live/"' in html

    def test_on_only_tasks_without_a_parent_show_and_parents_keep_their_progress(
        self, client: Client, person: User
    ) -> None:
        board_id, parent_id, (todo, doing) = _family(person, 0, 1)
        columns = list_columns.execute(workspace_id_of(person), board_id)
        alone = create_task.execute(
            workspace_id_of(person), columns[1].id, TaskData(title="Alone"), actor=a_person()
        )
        client.force_login(person)

        html = client.get(board_page(board_id), {"subtasks": "hide"}).content.decode()

        for child in (todo, doing):
            assert f'data-task="{child}"' not in html
            assert f'<li hidden data-hidden-subtask="{child}"></li>' in html
        assert f'data-task="{alone.id}"' in html
        assert "Subtasks: 0 of 2 done." in _card_html(html, parent_id)
        assert (
            f'<span id="count-{columns[1].id}" class="font-medium text-text-3" '
            'aria-label="1 task">1</span>'
        ) in html
        assert _hidden_note(html, columns[0].id) == "1 subtask hidden"
        assert _hidden_note(html, columns[1].id) == "1 subtask hidden"
        assert _hidden_note(html, columns[-1].id) is None
        assert '<span class="max-2xl:sr-only">· 2 subtasks hidden</span>' in html
        assert (
            f'<a id="filter-chip-subtasks" href="{board_page(board_id)}" class="subtasks-chip max-sm:hidden" '
            'aria-label="Show subtasks again"'
        ) in html
        item = re.search(r'<input [^>]*id="filter-subtasks"[^>]*>', html)
        assert item is not None
        assert f'hx-get="{board_page(board_id)}"' in item.group(0)
        assert " checked" in item.group(0)
        assert 'aria-label="Filter cards, 1 active"' in html
        assert f'data-live-url="/b/{board_id}/live/?subtasks=hide"' in html

    def test_a_done_subtask_stays_grouped_under_its_parent_not_counted_as_hidden(
        self, client: Client, person: User
    ) -> None:
        board_id, _, (_, done) = _family(person, 1, -1)
        last = list_columns.execute(workspace_id_of(person), board_id)[-1]
        client.force_login(person)

        html = client.get(board_page(board_id), {"subtasks": "hide"}).content.decode()

        assert f'<li hidden data-folded="{done}"></li>' in html
        assert "1 done subtask is grouped under its parent card." in html
        assert _hidden_note(html, last.id) is None
        assert '<span class="max-2xl:sr-only">· 1 subtask hidden</span>' in html

    def test_a_subtask_waiting_on_you_still_counts_on_its_parent_and_the_pill(
        self, client: Client, person: User
    ) -> None:
        board_id, parent_id, (child,) = _family(person, 1)
        agent = AgentFactory.create(board_id=board_id)
        request_approval.execute(
            Actor.agent(agent.id), workspace_id_of(person), child, "Ship it?", None, "k82"
        )
        client.force_login(person)

        html = client.get(board_page(board_id), {"subtasks": "hide"}).content.decode()

        assert "Subtasks: 0 of 1 done, 1 waiting on you." in _card_html(html, parent_id)
        assert re.search(r"<b [^>]*data-waiting-here>1</b>", _pill(html))

    def test_any_other_value_leaves_the_board_as_before(self, client: Client, person: User) -> None:
        board_id, _, (child,) = _family(person, 1)
        client.force_login(person)

        html = client.get(board_page(board_id), {"subtasks": "bogus"}).content.decode()

        assert f'data-task="{child}"' in html
        assert 'id="filter-chip-subtasks"' not in html

    def test_the_live_board_keeps_the_filter(self, client: Client, person: User) -> None:
        board_id, _, (child,) = _family(person, 1)
        client.force_login(person)

        hidden = client.get(f"/b/{board_id}/live/", {"subtasks": "hide", "v": "stale"})
        shown = client.get(f"/b/{board_id}/live/", {"v": "stale"})

        assert f'data-task="{child}"' not in hidden.content.decode()
        assert f'<li hidden data-hidden-subtask="{child}"></li>' in hidden.content.decode()
        assert 'id="label-filter-bar" hx-swap-oob="true"' in hidden.content.decode()
        assert 'id="filter-chip-subtasks"' in hidden.content.decode()
        assert '<span class="max-2xl:sr-only">· 1 subtask hidden</span>' in hidden.content.decode()
        assert f'data-task="{child}"' in shown.content.decode()

    def test_the_live_poll_filters_and_still_announces_and_names_the_change(
        self, client: Client, person: User
    ) -> None:
        # K39/K40 on the filtered board: a subtask someone else creates stays
        # hidden, yet it is read out and its id goes out for the outline.
        board_id, parent_id, _ = _family(person, 1)
        todo = list_columns.execute(workspace_id_of(person), board_id)[0]
        client.force_login(person)
        cursor = client.get(f"/b/{board_id}/live/")["X-Board-Cursor"]
        other = UserFactory.create(first_name="Ana", last_name="Lima")
        child = create_task.execute(
            workspace_id_of(person),
            todo.id,
            TaskData(title="Spec"),
            actor=Actor.person(other.id),
            parent_id=parent_id,
        )

        response = client.get(
            f"/b/{board_id}/live/",
            {"subtasks": "hide", "v": "stale", "since": cursor, "seen": cursor},
        )

        html = response.content.decode()
        assert f'<li hidden data-hidden-subtask="{child.id}"></li>' in html
        assert f'data-task="{child.id}"' not in html
        assert _hidden_note(html, todo.id) == "1 subtask hidden"
        assert announcement(response) == "Ana Lima created D1.2 “Spec” in To do."
        assert response["X-Board-Changed-Tasks"] == str(child.id)

    def test_the_task_deep_link_keeps_the_filter(self, client: Client, person: User) -> None:
        _, parent_id, (child,) = _family(person, 1)
        client.force_login(person)

        html = client.get(card_page(parent_id), {"subtasks": "hide"}).content.decode()

        assert f'<li hidden data-hidden-subtask="{child}"></li>' in html

    def test_column_controls_keep_the_filter(self, client: Client, person: User) -> None:
        board_id, _, _ = _family(person, 1)
        columns = list_columns.execute(workspace_id_of(person), board_id)
        client.force_login(person)

        html = client.get(board_page(board_id), {"subtasks": "hide"}).content.decode()
        rename = client.post(
            f"/columns/{columns[0].id}/rename/?subtasks=hide", {"name": "Ideas"}, headers=HTMX
        )
        plain = client.post(f"/columns/{columns[0].id}/rename/", {"name": "Ideas 2"})

        assert f'hx-post="/columns/{columns[0].id}/rename/?subtasks=hide"' in html
        assert f'data-reorder-url="/b/{board_id}/columns/order/?subtasks=hide"' in html
        assert rename["Location"] == f"{board_page(board_id)}?subtasks=hide"
        assert plain["Location"] == f"{board_page(board_id)}"


def _chip(html: str) -> str:
    """The agents chip (K180): from its container to the Waiting pill that
    follows it on the page (or to the end of a poll's answer)."""
    start = html.index('<div id="agents-chip"')
    end = html.find('<details id="waiting"', start)
    return html[start : end if end != -1 else None]


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentsChip:
    """K180 (Design v2, request 161): a chip next to Waiting on you, from
    get_board_summary's `unattended`. K336: always there, neutral with the
    last run while agents attend the board, amber while nobody does."""

    @staticmethod
    def board_with_an_agent(person: User) -> tuple[int, int, Actor, list[int]]:
        workspace_id = workspace_id_of(person)
        board = create_board.execute(workspace_id, BoardData(name="Sales"))
        agent = Actor.agent(AgentFactory.create(board=board, name="SDR").id)
        columns = [c.id for c in list_columns.execute(workspace_id, board.id)]
        return workspace_id, board.id, agent, columns

    def agent_card(self, person: User, title: str = "Call Acme") -> tuple[int, int, Actor]:
        """A card in the first column with an agent that reported once."""
        workspace_id, board_id, agent, columns = self.board_with_an_agent(person)
        task = create_task.execute(
            workspace_id, columns[0], TaskData(title=title), actor=a_person()
        )
        assign_task.execute(workspace_id, task.id, agent, actor=a_person())
        set_agent_status.execute(agent, task.id, AgentStatus.STOPPED)
        return board_id, task.id, agent

    def test_a_card_waiting_for_an_agent_leaves_the_chip_active(
        self, client: Client, person: User
    ) -> None:
        # K346: an agent wrote 1 min ago on one card while another waited
        # 2 h 40 min for an agent's reply. The chip speaks of the board's
        # agents only (active, never "idle"); the waiting card says so on
        # itself, and the popover names it in a secondary line.
        board_id, task_id, agent = self.agent_card(person)
        workspace_id = workspace_id_of(person)
        add_comment.execute(workspace_id, task_id, "Any news?", actor=a_person())
        quiet_for(task_id, timedelta(hours=2, minutes=40))
        columns = [c.id for c in list_columns.execute(workspace_id, board_id)]
        busy = create_task.execute(workspace_id, columns[0], TaskData(title="Busy"), actor=agent)
        quiet_for(busy.id, timedelta(minutes=1, seconds=5))
        key = _key_of(person, task_id)
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()
        chip = _chip(html)

        assert 'data-state="active"' in chip
        assert "idle" not in chip.lower()
        assert "agents-chip-alert" not in chip
        assert "data-dismiss-key" not in chip
        assert '<span class="max-lg:sr-only">Agents ran 1 min ago</span>' in chip
        assert "1 card waiting for an agent:" in chip
        assert f'href="/t/{task_id}/"' in chip and f">{key}</a>" in chip
        card = html[html.index(f'id="board-card-{task_id}"') :]
        card = card[: card.index("</article>")]
        assert "data-stalled>No agent reply for 2 h 40 min</p>" in card

    def test_no_agent_activity_for_7_hours(self, client: Client, person: User) -> None:
        board_id, task_id, _ = self.agent_card(person)
        quiet_for(task_id, timedelta(hours=7, minutes=5))
        client.force_login(person)

        chip = _chip(client.get(board_page(board_id)).content.decode())

        assert 'data-state="idle"' in chip
        assert '<span class="max-lg:sr-only">No update · 7 h</span>' in chip
        assert "No agent has worked here for 7 hours" in chip
        assert 'href="/t/' not in chip

    def test_a_board_no_agent_ever_worked_on_has_its_agents_off(
        self, client: Client, person: User
    ) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        chip = _chip(client.get(board_page(board.id)).content.decode())

        assert 'data-state="off"' in chip
        assert '<span class="max-lg:sr-only">Agents off</span>' in chip
        assert "agents-dot agents-dot-off" in chip
        assert "Turn on your agents" in chip
        assert ">Later</button>" in chip
        # Created over MCP (no form): only the chip, the popover stays shut.
        assert "data-auto-open" not in chip

    def test_an_attended_board_says_when_agents_last_ran(
        self, client: Client, person: User
    ) -> None:
        # K336: neutral chip, green dot, the last run and only "Keep it running".
        board_id, task_id, _ = self.agent_card(person)
        quiet_for(task_id, timedelta(minutes=12, seconds=5))
        client.force_login(person)

        chip = _chip(client.get(board_page(board_id)).content.decode())

        assert 'data-state="active"' in chip
        assert "data-dismiss-key" not in chip
        assert "agents-chip-alert" not in chip
        assert '<span class="agents-dot agents-dot-ok" aria-hidden="true"></span>' in chip
        assert '<span class="max-lg:sr-only">Agents ran 12 min ago</span>' in chip
        # K408.2: below 640px only the dot shows; the label stays its name.
        assert ">12 min<" not in chip
        assert '<span class="agents-caret max-lg:hidden" aria-hidden="true">▾</span>' in chip
        assert ">Agents are running</h2>" in chip
        assert "An agent last worked on this board 12 min ago." in chip
        assert 'id="agents-keep-running"' in chip
        assert "data-agents-dismiss" not in chip

    def test_a_board_with_no_work_for_agents_never_waits(
        self, client: Client, person: User
    ) -> None:
        # A person spoke last 3 h ago, but on a card no agent is on, and
        # on one already done: nothing waits for an agent.
        board_id, done_id, agent = self.agent_card(person)
        workspace_id = workspace_id_of(person)
        columns = [c.id for c in list_columns.execute(workspace_id, board_id)]
        move_task.execute(workspace_id, done_id, columns[-1], actor=a_person())
        loose = create_task.execute(
            workspace_id, columns[0], TaskData(title="Nobody's"), actor=a_person()
        )
        add_comment.execute(workspace_id, loose.id, "Anyone?", actor=a_person())
        quiet_for(loose.id, timedelta(hours=3))
        quiet_for(done_id, timedelta(hours=3))
        set_agent_status.execute(agent, done_id, AgentStatus.NONE)
        client.force_login(person)

        chip = _chip(client.get(board_page(board_id)).content.decode())

        assert 'data-state="active"' in chip

    def test_names_when_to_ask_again(self, client: Client, person: User) -> None:
        # Time alone moves the chip, with no write to move the version: the
        # board asks again when its words change (tasks/live.js), here the
        # minute "Agents ran 30 min ago" turns to 31 (K336).
        board_id, task_id, _ = self.agent_card(person)
        since = quiet_for(task_id, timedelta(minutes=30))
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        at = int((since + timedelta(minutes=31)).timestamp())
        assert re.search(rf'<div id="agents-chip"[^>]* data-refresh-at="{at}"', html)

    def test_a_board_created_from_the_form_opens_the_popover_once(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        first = client.post(
            "/boards/new/", {"name": "After-sales", "template": "blank"}, follow=True
        )
        again = client.get(first.redirect_chain[-1][0])

        assert "data-auto-open" in _chip(first.content.decode())
        assert "data-auto-open" not in _chip(again.content.decode())

    def test_the_live_poll_carries_the_chip_out_of_band(self, client: Client, person: User) -> None:
        board_id, task_id, _ = self.agent_card(person)
        quiet_for(task_id, timedelta(hours=7))
        client.force_login(person)

        response = client.get(f"/b/{board_id}/live/", {"v": "stale"})

        chip = _chip(response.content.decode())
        assert re.match(r'<div id="agents-chip" hx-swap-oob="true"', chip)
        assert 'data-state="idle"' in chip
        assert "data-auto-open" not in chip

    def test_the_board_page_loads_the_chip_script(self, client: Client, person: User) -> None:
        board = create_board.execute(workspace_id_of(person), BoardData(name="Sales"))
        client.force_login(person)

        html = client.get(board_page(board.id)).content.decode()

        assert html.index("boards/agents_chip.js") < html.index("tasks/motion.js")


def _key_of(person: User, task_id: int) -> str:
    """The card's key (K68), as the board shows it."""
    return get_task.execute(workspace_id_of(person), task_id).key
