"""Filter the board by card field (K276.2): `f.` in the URL, chips, badge,
"+ Add field filter". The rule is list_tasks' own (K276.1)."""

import re

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.actors import Actor
from apps.boards._page_helpers import board_page, card_page
from apps.tasks._field_filter_helpers import FieldBoard, field_board
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_tag, create_tag, create_task, update_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def board(person: User) -> FieldBoard:
    return field_board(person.membership.workspace_id)


def _page(client: Client, person: User, board: FieldBoard, query: str = "") -> str:
    client.force_login(person)
    response = client.get(board_page(board.board_id) + query)
    assert response.status_code == 200, response.status_code
    return response.content.decode()


def _shown(html: str) -> set[int]:
    """The cards drawn on the board (a filtered-out card is an empty place)."""
    return {int(task) for task in re.findall(r'<article[^\n]*?data-task="(\d+)"', html)}


def _filtered_out(html: str) -> set[int]:
    return {int(task) for task in re.findall(r'data-filtered-out="(\d+)"', html)}


def _bar(html: str) -> str:
    return html.split('id="label-filter-bar"', 1)[1].split("</div>", 1)[0]


def _menu(html: str) -> str:
    return html.split('id="board-filter"', 1)[1].split("</details>", 1)[0]


def _chips(bar: str) -> list[tuple[str, str]]:
    """Each field chip's (href, aria-label)."""
    return re.findall(r'<a id="field-chip-\w+" href="([^"]*)"[^>]*aria-label="([^"]*)"', bar)


class TestFilteredBoard:
    def test_a_select_filter_keeps_its_cards_and_says_so(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        html = _page(client, person, board, "?f.risk.in=High")

        assert _shown(html) == {board.high}
        assert _filtered_out(html) == {board.low, board.blank, board.archived_field}
        bar = _bar(html)
        assert "Filtered by" in bar
        assert _chips(bar) == [(f"{board_page(board.board_id)}", "Remove filter Risk: High")]
        assert '<span class="text-text-2">Risk:</span> High' in bar
        assert ">1</b> of 4 cards match" in bar
        assert 'aria-label="Filter cards, 1 active"' in html
        assert 'aria-label="1 of 4 cards"' in html
        assert f'data-live-url="/b/{board.board_id}/live/?f.risk.in=High"' in html

    def test_fields_and_labels_and_hidden_subtasks_combine_with_and(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        actor = Actor.person(person.id)
        urgent = create_tag.execute(
            board.workspace_id, board.board_id, "Urgent", "red", actor=actor
        )
        add_tag.execute(board.workspace_id, board.low, urgent.id, actor=actor)
        add_tag.execute(board.workspace_id, board.blank, urgent.id, actor=actor)
        child = create_task.execute(
            board.workspace_id,
            board.column_ids[0],
            TaskData(title="Child"),
            actor=actor,
            parent_id=board.low,
        ).id
        add_tag.execute(board.workspace_id, child, urgent.id, actor=actor)

        query = f"?subtasks=hide&labels={urgent.id}&f.estimate.max=9&f.pr=empty"
        html = _page(client, person, board, query)

        assert _shown(html) == {board.low}
        assert board.blank in _filtered_out(html)
        assert 'aria-label="Filter cards, 4 active"' in html
        bar = _bar(html)
        assert [label for _, label in _chips(bar)] == [
            "Remove filter Estimate: ≤ 9",
            "Remove filter PR: is empty",
        ]
        # Each chip's remove link keeps the other filters.
        assert _chips(bar)[0][0] == (
            f"{board_page(board.board_id)}?subtasks=hide&amp;labels={urgent.id}&amp;f.pr=empty"
        )
        assert ">1</b> of 4 cards match" in bar

    def test_the_label_and_subtask_toggles_keep_the_field_filter(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        actor = Actor.person(person.id)
        urgent = create_tag.execute(
            board.workspace_id, board.board_id, "Urgent", "red", actor=actor
        )

        menu = _menu(_page(client, person, board, "?f.pr=set"))

        assert f'hx-get="{board_page(board.board_id)}?subtasks=hide&amp;f.pr=set"' in menu
        assert f'hx-get="{board_page(board.board_id)}?labels={urgent.id}&amp;f.pr=set"' in menu

    def test_clear_filters_drops_every_filter(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        html = _page(client, person, board, "?subtasks=hide&f.risk=empty&f.pr=set")

        assert (
            re.findall(r'<a href="([^"]*)" data-filter-clear', html)
            == [f"{board_page(board.board_id)}"] * 2
        )

    def test_no_card_matches_says_so_in_the_column(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        html = _page(client, person, board, "?f.estimate.min=100")

        assert _shown(html) == set()
        assert ">0</b> of 4 cards match" in _bar(html)
        assert html.count("No cards match here.") == 3


class TestCanonicalUrl:
    @pytest.mark.parametrize(
        ("query", "canonical"),
        [
            ("?f.size=set", ""),
            ("?f.old=set", ""),
            ("?f.risk.in=Huge", ""),
            ("?f.due.min=soon", ""),
            ("?f.pr=set&f.risk.in=low&f.risk.in=High", "?f.risk.in=Low&f.risk.in=High&f.pr=set"),
            ("?f.pr=set&f.risk.in=High", "?f.risk.in=High&f.pr=set"),
            ("?subtasks=hide&f.risk=in&f.risk.in=Low", "?subtasks=hide&f.risk.in=Low"),
            ("?f.due=range&f.due.min=&f.due.max=2026-11-30", "?f.due.max=2026-11-30"),
            ("?f.pr.has=+x.io+", "?f.pr.has=x.io"),
        ],
    )
    def test_a_link_lands_on_its_canonical_url(
        self, client: Client, person: User, board: FieldBoard, query: str, canonical: str
    ) -> None:
        client.force_login(person)

        response = client.get(board_page(board.board_id) + query)

        assert response.status_code == 302
        assert response["Location"] == board_page(board.board_id) + canonical

    def test_a_canonical_link_renders(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        html = _page(client, person, board, "?f.pr.has=x.io")

        assert _shown(html) == {board.high}

    def test_a_task_link_keeps_the_filter_canonical(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        client.force_login(person)

        response = client.get(card_page(board.low) + "?f.risk.in=Low&f.size=set")

        assert response.status_code == 302
        assert response["Location"] == f"{card_page(board.low)}?f.risk.in=Low"


class TestLivePoll:
    def test_the_poll_keeps_the_field_filter(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        client.force_login(person)
        update_task.execute(
            board.workspace_id,
            board.blank,
            TaskEdit(fields={"risk": "High"}),
            actor=Actor.person(person.id),
        )

        live = client.get(
            f"/b/{board.board_id}/live/", {"f.risk.in": "High", "v": "stale"}
        ).content.decode()

        assert _shown(live) == {board.high, board.blank}
        assert 'id="board-filter" class="relative flex-none" data-menu data-filter hx-swap-oob' in (
            live
        )
        assert 'data-view-query="?f.risk.in=High"' in live
        assert ">2</b> of 4 cards match" in _bar(live)


class TestColumnActions:
    """Every column control posts to its URL plus the board's view query and
    comes back to the board with that view: Hide subtasks, labels and `f.`.
    The K304 barrier's proof: it failed when _back_to_board rebuilt the
    view by hand (bfda490) instead of through parse_board_view."""

    @pytest.mark.parametrize("action", ["add", "rename", "reorder", "remove"])
    def test_every_route_back_to_the_board_keeps_the_view_query(
        self, client: Client, person: User, board: FieldBoard, action: str
    ) -> None:
        urgent = create_tag.execute(
            board.workspace_id, board.board_id, "Urgent", "red", actor=Actor.person(person.id)
        )
        first, second = board.column_ids[0], board.column_ids[1]
        url, data = {
            "add": (f"/b/{board.board_id}/columns/", {"name": "Ideas"}),
            "rename": (f"/columns/{second}/rename/", {"name": "Ideas"}),
            "reorder": (
                f"/b/{board.board_id}/columns/order/",
                {"column_ids": ",".join(map(str, [second, first, *board.column_ids[2:]]))},
            ),
            "remove": (f"/columns/{second}/remove/", {}),
        }[action]
        view = f"?subtasks=hide&labels={urgent.id}&f.risk.in=High&f.pr=set"
        client.force_login(person)

        response = client.post(url + view, data)

        assert response.status_code == 302
        assert response["Location"] == board_page(board.board_id) + view
        # The swapped board is that view, already canonical: the live poll
        # and the chips keep the filter.
        back = client.get(response["Location"])
        assert back.status_code == 200
        assert f'data-view-query="{view.replace("&", "&amp;")}"' in back.content.decode()


class TestAddFieldFilterPanel:
    def test_the_menu_lists_the_active_filters_and_the_fields_to_add(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        menu = _menu(_page(client, person, board, "?f.risk.in=High"))

        assert ">Fields</legend>" in menu
        assert "<b>Risk</b> <span>High</span>" in menu
        assert 'aria-label="Edit Risk filter"' in menu
        assert 'aria-label="Remove Risk filter"' in menu
        assert "+ Add field filter" in menu
        picks = re.findall(r'data-field-pick="(\w+)"', menu)
        assert picks == ["estimate", "due", "pr"]
        assert "old" not in re.findall(r'data-field-form="(\w+)"', menu)

    def test_each_apply_form_keeps_the_rest_of_the_view(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        menu = _menu(_page(client, person, board, "?subtasks=hide&f.risk.in=High&f.pr=set"))

        form = menu.split('data-field-form="risk"', 1)[1].split("</form>", 1)[0]
        hidden = re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form)
        assert hidden == [("subtasks", "hide"), ("f.pr", "set")]
        radios = re.findall(r'<input type="radio" name="f\.risk" value="(\w+)"( checked)?', form)
        assert radios == [("in", " checked"), ("set", ""), ("empty", "")]
        assert re.findall(r'name="f\.risk\.in" value="(\w+)"( checked)?', form) == [
            ("Low", ""),
            ("High", " checked"),
        ]

    def test_a_range_and_a_text_field_offer_their_inputs(
        self, client: Client, person: User, board: FieldBoard
    ) -> None:
        menu = _menu(_page(client, person, board, "?f.due.min=2026-11-01"))

        due = menu.split('data-field-form="due"', 1)[1].split("</form>", 1)[0]
        assert 'type="date" name="f.due.min" value="2026-11-01"' in due
        assert 'type="date" name="f.due.max" value=""' in due
        pr = menu.split('data-field-form="pr"', 1)[1].split("</form>", 1)[0]
        assert re.findall(r'name="f\.pr" value="(\w+)"', pr) == ["has", "set", "empty"]
        assert 'type="text" name="f.pr.has"' in pr

    def test_a_board_without_fields_has_no_field_group(self, client: Client, person: User) -> None:
        client.force_login(person)
        from apps.boards._column_helpers import new_board

        _, board_id, _ = new_board(person.membership.workspace_id)
        html = client.get(board_page(board_id)).content.decode()

        assert ">Fields</legend>" not in html


def test_a_field_filter_takes_the_same_queries_for_4_and_24_tasks(
    client: Client, person: User, board: FieldBoard
) -> None:
    client.force_login(person)
    url = f"{board_page(board.board_id)}?f.risk=set"
    actor = Actor.person(person.id)
    with CaptureQueriesContext(connection) as few:
        client.get(url)
    for n in range(20):
        task = create_task.execute(
            board.workspace_id, board.column_ids[1], TaskData(title=f"M{n}"), actor=actor
        )
        update_task.execute(
            board.workspace_id, task.id, TaskEdit(fields={"risk": "Low"}), actor=actor
        )
    with CaptureQueriesContext(connection) as many:
        html = client.get(url).content.decode()

    assert len(_shown(html)) == 22
    assert len(few) == len(many)
