"""The live list of the onboarding's talk screen and the "ready" screen
(K189.2): what the AI has built, read from the board, never simulated."""

import re
from typing import TYPE_CHECKING

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.actors import Actor
from apps.agents.domain.entities import AgentColor, AgentData
from apps.agents.usecases import create_agent
from apps.boards._page_helpers import board_page, card_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.playbooks.usecases import update_playbook
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_comment, create_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

if TYPE_CHECKING:
    from apps.boards.models import Board
    from apps.tasks.models import Task

TALK = "/boards/welcome/talk/?app=claude"
HTMX = {"HX-Request": "true"}


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def workspace_id_of(user: User) -> int:
    return user.membership.workspace_id


def make_board(user: User, name: str = "Sales") -> "Board":
    return create_board.execute(
        workspace_id_of(user), BoardData(name=name), actor=Actor.person(user.pk)
    )


def add_helper(user: User, board: "Board", name: str = "Triage") -> Actor:
    agent = create_agent.execute(
        workspace_id_of(user),
        AgentData(name=name, color=AgentColor.GREEN),
        actor=Actor.person(user.pk),
        board_id=board.pk,
    )
    return Actor.agent(agent.pk)


def write_rules(user: User, board: "Board") -> None:
    update_playbook.execute(
        workspace_id_of(user), "# Rules", actor=Actor.person(user.pk), board_id=board.pk
    )


def work_a_card(user: User, board: "Board", agent: Actor, title: str = "First lead") -> "Task":
    workspace_id = workspace_id_of(user)
    column_id = list_columns.execute(workspace_id, board.pk)[0].id
    task = create_task.execute(
        workspace_id, column_id, TaskData(title=title), actor=Actor.person(user.pk)
    )
    add_comment.execute(workspace_id, task.id, "On it.", actor=agent)
    return task


def steps(text: str) -> list[tuple[str, str]]:
    """The list's lines as (label, "done" | "todo"), top to bottom."""
    return [
        (label, state)
        for state, label in re.findall(
            r'<li class="wl-step[^"]*" data-step="(done|todo)">.*?'
            r'<span class="wl-step-label">([^<]+)</span>',
            text,
            re.S,
        )
    ]


def visible_text(fragment: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment)).strip()


def heading(text: str) -> str:
    match = re.search(r"<h1[^>]*>(.*?)</h1>", text, re.S)
    assert match is not None
    return re.sub(r"<[^>]+>", "", match.group(1)).strip()


def seen_of(text: str) -> str:
    match = re.search(r'hx-get="/boards/welcome/talk/\?app=claude&amp;seen=([^"]+)"', text)
    assert match is not None
    return match.group(1)


LABELS = ["Board created", "AI helpers added", "Rules written", "First card worked"]


def states(*done: bool) -> list[tuple[str, str]]:
    return [(label, "done" if d else "todo") for label, d in zip(LABELS, done, strict=True)]


@pytest.mark.integration
@pytest.mark.django_db
class TestLiveList:
    """Each line follows what the board has, read on the server."""

    def test_without_a_board_nothing_is_done_yet(self, client: Client, person: User) -> None:
        client.force_login(person)

        text = client.get(TALK).text

        assert steps(text) == states(False, False, False, False)
        assert "/boards/welcome/ready/" not in text

    def test_a_board_shows_its_name_its_stages_and_the_way_to_it(
        self, client: Client, person: User
    ) -> None:
        board = make_board(person)
        client.force_login(person)

        text = client.get(TALK).text

        assert steps(text) == states(True, False, False, False)
        assert "Sales: To do → Doing → Done" in visible_text(text)
        assert f'<a href="/boards/welcome/ready/?board={board.pk}"' in text
        assert "See my board" in visible_text(text)

    def test_ai_helpers_show_by_name(self, client: Client, person: User) -> None:
        board = make_board(person)
        add_helper(person, board, "Triage")
        add_helper(person, board, "Closer")
        client.force_login(person)

        text = client.get(TALK).text

        assert steps(text) == states(True, True, False, False)
        assert "Closer, Triage" in visible_text(text)

    def test_rules_written_once_the_board_has_a_playbook(
        self, client: Client, person: User
    ) -> None:
        board = make_board(person)
        add_helper(person, board)
        write_rules(person, board)
        client.force_login(person)

        assert steps(client.get(TALK).text) == states(True, True, True, False)

    def test_first_card_worked_once_an_agent_writes_on_a_card(
        self, client: Client, person: User
    ) -> None:
        board = make_board(person)
        agent = add_helper(person, board)
        write_rules(person, board)
        work_a_card(person, board, agent)
        client.force_login(person)

        text = client.get(TALK).text

        assert steps(text) == states(True, True, True, True)
        # All done: the page stops checking.
        assert "hx-trigger" not in text

    def test_first_card_worked_links_to_the_card_the_agent_wrote_on(
        self, client: Client, person: User
    ) -> None:
        board = make_board(person)
        agent = add_helper(person, board)
        task = work_a_card(person, board, agent)
        work_a_card(person, board, agent, title="Second lead")
        client.force_login(person)

        text = client.get(TALK).text

        # Under "First card worked": the deep link opens the board with the
        # card's modal (boards:task).
        line = text.split("First card worked", 1)[1].split("</li>", 1)[0]
        link = re.search(r'<a href="([^"]+)" class="wl-first-card">(.*?)</a>', line, re.S)
        assert link is not None
        assert link.group(1) == f"{card_page(task.id)}"
        assert visible_text(link.group(2)) == f"{task.key} First lead →"
        assert f"<code>{task.key}</code>" in link.group(2)
        assert client.get(link.group(1)).status_code == 200

    def test_no_card_link_before_an_agent_writes(self, client: Client, person: User) -> None:
        board = make_board(person)
        work_a_card(person, board, Actor.person(person.pk))
        client.force_login(person)

        assert "wl-first-card" not in client.get(TALK).text

    def test_a_card_a_person_works_does_not_count(self, client: Client, person: User) -> None:
        board = make_board(person)
        work_a_card(person, board, Actor.person(person.pk))
        client.force_login(person)

        assert steps(client.get(TALK).text) == states(True, False, False, False)

    def test_follows_the_newest_board(self, client: Client, person: User) -> None:
        make_board(person, "Aaa old")
        newest = make_board(person, "Zzz new")
        add_helper(person, newest)
        client.force_login(person)

        text = client.get(TALK).text

        assert steps(text) == states(True, True, False, False)
        assert f"?board={newest.pk}" in text

    def test_nothing_animates_on_the_first_load(self, client: Client, person: User) -> None:
        make_board(person)
        client.force_login(person)

        text = client.get(TALK).text

        assert "wl-step-fresh" not in text

    def test_the_list_does_not_announce_itself_but_its_changes_are_announced(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        text = client.get(TALK).text

        assert re.search(r'<ol class="wl-steps"(?![^>]*aria-live)', text)
        assert '<p id="wl-build-news" class="sr-only" role="status" aria-live="polite"></p>' in text


@pytest.mark.integration
@pytest.mark.django_db
class TestLiveListCheck:
    """The page checks its own address (htmx, every 5 s while visible)."""

    def test_an_unchanged_list_answers_no_content(self, client: Client, person: User) -> None:
        client.force_login(person)
        seen = seen_of(client.get(TALK).text)

        response = client.get(f"{TALK}&seen={seen}", headers=HTMX)

        assert response.status_code == 204
        assert "HX-Request" in response["Vary"]

    def test_a_change_redraws_the_list_and_announces_only_what_got_done(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)
        seen = seen_of(client.get(TALK).text)
        board = make_board(person)
        add_helper(person, board)

        response = client.get(f"{TALK}&seen={seen}", headers=HTMX)

        assert response.status_code == 200
        assert "HX-Request" in response["Vary"]
        assert "<h1" not in response.text  # the fragment, not the page
        assert steps(response.text) == states(True, True, False, False)
        assert (
            re.findall(r'class="wl-step wl-step-fresh" data-step="done"', response.text)
            == ['class="wl-step wl-step-fresh" data-step="done"'] * 2
        )
        assert (
            '<span hx-swap-oob="innerHTML:#wl-build-news">'
            "Board created. AI helpers added. 2 of 4 done.</span>"
        ) in response.text
        # It goes on checking from what it shows now.
        assert seen_of(response.text) != seen

    def test_the_buttons_keep_their_ids_across_a_redraw_so_focus_stays(
        self, client: Client, person: User
    ) -> None:
        # K189.2 review: the redraw replaces #wl-build (outerHTML). htmx gives
        # the focus back to the element with the id the focused one had, so
        # each button slot keeps one id: Back, then "Make a board myself
        # instead" that becomes "See my board" in the same place.
        client.force_login(person)
        page = client.get(TALK).text
        board = make_board(person)

        redrawn = client.get(f"{TALK}&seen={seen_of(page)}", headers=HTMX).text

        back = '<a href="/boards/welcome/connect/?app=claude" id="wl-build-back"'
        assert back in page and back in redrawn
        assert '<a href="/boards/welcome/board/" id="wl-build-next"' in page
        assert f'<a href="/boards/welcome/ready/?board={board.id}" id="wl-build-next"' in redrawn

    def test_the_check_stops_once_every_step_is_done(self, client: Client, person: User) -> None:
        client.force_login(person)
        seen = seen_of(client.get(TALK).text)
        board = make_board(person)
        work_a_card(person, board, add_helper(person, board))
        write_rules(person, board)

        response = client.get(f"{TALK}&seen={seen}", headers=HTMX)

        assert steps(response.text) == states(True, True, True, True)
        assert "hx-get" not in response.text.split("hx-swap-oob")[0]

    def test_the_first_card_is_announced_by_its_key(self, client: Client, person: User) -> None:
        board = make_board(person)
        agent = add_helper(person, board)
        write_rules(person, board)
        client.force_login(person)
        seen = seen_of(client.get(TALK).text)
        task = work_a_card(person, board, agent)

        response = client.get(f"{TALK}&seen={seen}", headers=HTMX)

        assert (
            '<span hx-swap-oob="innerHTML:#wl-build-news">'
            f"First card worked: {task.key}. 4 of 4 done.</span>"
        ) in response.text
        # The link comes in with the check's pop (wl-step-fresh, app.css).
        assert re.search(
            r'class="wl-step wl-step-fresh" data-step="done">(?:(?!</li>).)*wl-first-card',
            response.text,
            re.S,
        )

    def test_asks_the_database_the_same_number_of_times_whatever_the_board_holds(
        self, client: Client, person: User
    ) -> None:
        board = make_board(person)
        agent = add_helper(person, board)
        work_a_card(person, board, agent)
        client.force_login(person)
        with CaptureQueriesContext(connection) as small:
            client.get(f"{TALK}&seen=x", headers=HTMX)
        for name in ("Closer", "Scout"):
            work_a_card(person, board, add_helper(person, board, name))

        with CaptureQueriesContext(connection) as large:
            client.get(f"{TALK}&seen=x", headers=HTMX)

        assert len(large) == len(small)


@pytest.mark.integration
@pytest.mark.django_db
class TestReadyScreen:
    """The end of the AI path: the board the AI made, then Open my board."""

    def test_shows_the_board_its_stages_and_its_ai_helpers(
        self, client: Client, person: User
    ) -> None:
        board = make_board(person, "Sales")
        add_helper(person, board, "Triage")
        add_helper(person, board, "Closer")
        client.force_login(person)

        response = client.get(f"/boards/welcome/ready/?board={board.pk}")

        assert response.status_code == 200
        assert heading(response.text) == "Sales is ready"
        text = visible_text(response.text)
        assert "Stages To do → Doing → Done" in text
        assert "AI helpers Closer, Triage" in text
        assert (
            f'<a href="{board_page(board.pk)}" class="cw-btn cw-btn-primary">Open my board</a>'
            in (response.text)
        )

    def test_without_ai_helpers_it_says_so(self, client: Client, person: User) -> None:
        board = make_board(person)
        client.force_login(person)

        text = visible_text(client.get(f"/boards/welcome/ready/?board={board.pk}").text)

        assert "AI helpers None yet" in text

    def test_never_says_the_board_is_checked_on_a_schedule(
        self, client: Client, person: User
    ) -> None:
        # Nothing tells whether a routine runs (K172): the screen says the
        # AI offers it and the board warns, never that it is scheduled.
        board = make_board(person)
        client.force_login(person)

        text = visible_text(client.get(f"/boards/welcome/ready/?board={board.pk}").text)

        assert "offers to check" in text
        for word in ("schedul", "running", "every hour", "mcp", "routine", "tool"):
            assert word not in text.lower()

    def test_a_board_of_another_workspace_is_not_found(self, client: Client, person: User) -> None:
        other = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        board = make_board(other)
        client.force_login(person)

        response = client.get(f"/boards/welcome/ready/?board={board.pk}")

        assert response.status_code == 404

    @pytest.mark.parametrize(
        "query",
        # K192: "²" (%C2%B2) passed isdigit() and crashed int(); 19 digits
        # overflowed the bigint lookup.
        ["", "?board=", "?board=abc", "?board=999999", "?board=%C2%B2", "?board=" + "9" * 19],
    )
    def test_no_board_or_an_unknown_one_is_not_found(
        self, client: Client, person: User, query: str
    ) -> None:
        client.force_login(person)
        client.raise_request_exception = False

        assert client.get(f"/boards/welcome/ready/{query}").status_code == 404
