"""Filter the board by label (K158.3). The UI says Labels; ids in the URL are tags."""

import re
from pathlib import Path

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.template import context_processors
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.agents.domain.actors import Actor
from apps.boards._page_helpers import board_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_tag, create_tag, create_task, delete_tag, list_task_cards
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def workspace_id(person: User) -> int:
    return person.membership.workspace_id


def _actor(person: User) -> Actor:
    return Actor.person(person.id)


def _board(workspace_id: int, name: str) -> tuple[int, list[int]]:
    board = create_board.execute(workspace_id, BoardData(name=name, template="blank"))
    columns = [column.id for column in list_columns.execute(workspace_id, board.id)]
    return board.id, columns


def _card(workspace_id: int, column_id: int, title: str, actor: Actor) -> int:
    return create_task.execute(workspace_id, column_id, TaskData(title=title), actor=actor).id


class Bugs:
    """The prototype's bugs board, small enough to count by hand.

    To do: Crash (P0, Android), Login (P1), Typo (none).
    In progress: Webhook (P0). Done: Share (P1).
    """

    def __init__(self, workspace_id: int, actor: Actor) -> None:
        self.board_id, columns = _board(workspace_id, "Symban — Bugs")
        todo, doing, done = columns
        self.p0 = create_tag.execute(workspace_id, self.board_id, "P0", "red", actor=actor)
        self.android = create_tag.execute(
            workspace_id, self.board_id, "Android", "green", actor=actor
        )
        self.p1 = create_tag.execute(workspace_id, self.board_id, "P1", "orange", actor=actor)
        self.crash = _card(workspace_id, todo, "Crash", actor)
        self.login = _card(workspace_id, todo, "Login", actor)
        self.typo = _card(workspace_id, todo, "Typo", actor)
        self.webhook = _card(workspace_id, doing, "Webhook", actor)
        self.share = _card(workspace_id, done, "Share", actor)
        add_tag.execute(workspace_id, self.crash, self.p0.id, actor=actor)
        add_tag.execute(workspace_id, self.crash, self.android.id, actor=actor)
        add_tag.execute(workspace_id, self.login, self.p1.id, actor=actor)
        add_tag.execute(workspace_id, self.webhook, self.p0.id, actor=actor)
        add_tag.execute(workspace_id, self.share, self.p1.id, actor=actor)
        self.actor = actor
        self.workspace_id = workspace_id


def _open(client: Client, person: User, board_id: int, labels: str | None = None) -> str:
    client.force_login(person)
    query = {} if labels is None else {"labels": labels}
    response = client.get(board_page(board_id), query)
    assert response.status_code == 200, response.status_code
    return response.content.decode()


@pytest.fixture
def token_with_label_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every CSRF token on the page holds "Q4", "P0" and "Android" (K170).

    A real token is 64 random letters and digits, so now and then it holds a
    short label name by chance; pinning it makes that chance a certainty.
    """
    token = "x" * 20 + "Q4P0Android" + "x" * 33
    monkeypatch.setattr(context_processors, "get_token", lambda request: token)


def _names(html: str, label: str) -> bool:
    """The page shows the label: its name as a word, never inside a random token."""
    return re.search(rf"\b{re.escape(label)}\b", html) is not None


def _filter_bar(html: str) -> str:
    return html.split('id="label-filter-bar"', 1)[1].split("</div>", 1)[0]


def _filter_menu(html: str) -> str:
    return html.split('id="board-filter"', 1)[1].split("</details>", 1)[0]


@pytest.mark.django_db
class TestBoardLabelFilter:
    def test_p0_shows_only_cards_with_that_label_and_says_so(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = Bugs(workspace_id, _actor(person))

        html = _open(client, person, bugs.board_id, str(bugs.p0.id))

        assert "Crash" in html and "Webhook" in html
        assert "Login" not in html and "Typo" not in html and "Share" not in html
        bar = _filter_bar(html)
        assert "Filtered by" in bar
        assert ">2</b> of 5 cards match any" in bar
        assert 'aria-label="Remove filter P0"' in bar
        assert 'href="/b/' in bar and "Clear filters" in bar
        assert 'aria-label="Filter cards, 1 active"' in html
        assert 'aria-label="1 of 3 cards"' in html
        assert 'aria-label="1 of 1 cards"' in html
        assert 'aria-label="0 of 1 cards"' in html
        assert html.count("No cards with these labels") == 1
        assert f'data-live-url="/b/{bugs.board_id}/live/?labels={bugs.p0.id}"' in html

    def test_the_bar_has_a_short_form_for_phones(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        # K408: below 640px the chips give way to "N filters · X of Y".
        bugs = Bugs(workspace_id, _actor(person))

        bar = _filter_bar(_open(client, person, bugs.board_id, str(bugs.p0.id)))

        assert (
            '<span class="sm:hidden">1 filter · <b class="font-semibold text-text">2</b> of 5</span>'
            in bar
        )
        assert 'aria-label="Clear filters"' in bar

    def test_two_labels_match_any_and_the_url_is_board_order(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = Bugs(workspace_id, _actor(person))
        client.force_login(person)
        # Asked as P1 then P0: the page keeps the board's creation order.
        response = client.get(board_page(bugs.board_id), {"labels": f"{bugs.p1.id},{bugs.p0.id}"})

        assert response.status_code == 302
        assert (
            response["Location"] == f"{board_page(bugs.board_id)}?labels={bugs.p0.id},{bugs.p1.id}"
        )

        html = client.get(response["Location"]).content.decode()

        assert "Crash" in html and "Login" in html and "Webhook" in html and "Share" in html
        assert "Typo" not in html
        assert ">4</b> of 5 cards match any" in _filter_bar(html)
        menu = _filter_menu(html)
        assert menu.index("P0") < menu.index("Android") < menu.index("P1")
        assert f'hx-get="{board_page(bugs.board_id)}?labels={bugs.p0.id}"' in menu
        assert 'hx-push-url="true"' in menu
        assert 'hx-select="#board-content"' in menu
        assert "hx-select-oob" in menu
        assert 'id="filter-label-' in menu
        assert "data-menu" in menu and "data-filter" in menu
        assert 'aria-label="Close filter"' in menu

    def test_clear_and_the_unfiltered_board_show_every_card(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = Bugs(workspace_id, _actor(person))
        product, _ = _board(workspace_id, "Symban — Product")

        filtered = _open(client, person, bugs.board_id, str(bugs.p0.id))
        plain = _open(client, person, bugs.board_id)

        assert f'href="{board_page(bugs.board_id)}"' in _filter_bar(filtered)
        assert "Filtered by" not in plain
        assert "Crash" in plain and "Login" in plain and "Typo" in plain
        assert 'aria-label="Filter cards"' in plain
        assert "Clear filters" in _filter_menu(plain)
        # The switcher drops the filter: another board starts unfiltered.
        assert f'href="{board_page(product)}"' in filtered
        assert f'href="{board_page(product)}?labels=' not in filtered

    @pytest.mark.usefixtures("token_with_label_names")
    def test_a_foreign_or_garbage_id_does_not_500_or_leak(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = Bugs(workspace_id, _actor(person))
        product, _ = _board(workspace_id, "Symban — Product")
        secret = create_tag.execute(workspace_id, product, "Q4", "indigo", actor=bugs.actor)
        client.force_login(person)

        foreign = client.get(board_page(bugs.board_id), {"labels": f"{secret.id},nope"})
        garbage = client.get(board_page(bugs.board_id), {"labels": "nope,0,-4," + "9" * 40})
        live = client.get(
            f"/b/{bugs.board_id}/live/",
            {"labels": f"nope,{secret.id}", "v": "0"},
        )

        assert foreign.status_code == 302
        assert foreign["Location"] == f"{board_page(bugs.board_id)}"
        assert not _names(client.get(foreign["Location"]).content.decode(), "Q4")
        assert garbage.status_code == 302
        assert garbage["Location"] == f"{board_page(bugs.board_id)}"
        assert live.status_code == 200
        assert not _names(live.content.decode(), "Q4")
        product_page = client.get(board_page(product)).content.decode()
        assert _names(_filter_menu(product_page), "Q4")
        assert not _names(product_page, "P0") and not _names(product_page, "Android")

    def test_deleting_a_label_drops_it_from_the_filter(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = Bugs(workspace_id, _actor(person))
        delete_tag.execute(workspace_id, bugs.p0.id, actor=bugs.actor)
        client.force_login(person)

        response = client.get(board_page(bugs.board_id), {"labels": f"{bugs.p0.id},{bugs.p1.id}"})

        assert response.status_code == 302
        assert response["Location"] == f"{board_page(bugs.board_id)}?labels={bugs.p1.id}"
        html = client.get(response["Location"]).content.decode()
        bar = _filter_bar(html)
        assert "Remove filter P0" not in bar
        assert "Remove filter P1" in bar
        assert "P0" not in _filter_menu(html)
        # Cards that only had P0 are no longer selected by it.
        assert "Webhook" not in html
        assert "Login" in html and "Share" in html

    def test_the_board_card_names_its_labels_above_the_title(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = Bugs(workspace_id, _actor(person))

        html = _open(client, person, bugs.board_id)
        card = html.split(f'id="board-card-{bugs.crash}"', 1)[1].split("</article>", 1)[0]

        assert "label-row" in card
        assert card.index("label-row") < card.index(">Crash")
        assert 'class="label"' in card
        assert "Labels: P0, Android" in card
        assert 'class="sr-only"' in card

    def test_column_links_keep_the_filter(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = Bugs(workspace_id, _actor(person))

        html = _open(client, person, bugs.board_id, str(bugs.p0.id))

        assert f"/columns/order/?labels={bugs.p0.id}" in html


class BugsWithSubtask(Bugs):
    """Bugs plus "Crash log", a P0 subtask of Crash in To do (K160)."""

    def __init__(self, workspace_id: int, actor: Actor) -> None:
        super().__init__(workspace_id, actor)
        todo = list_columns.execute(workspace_id, self.board_id)[0].id
        self.crash_log = create_task.execute(
            workspace_id, todo, TaskData(title="Crash log"), actor=actor, parent_id=self.crash
        ).id
        add_tag.execute(workspace_id, self.crash_log, self.p0.id, actor=actor)


def _view(client: Client, person: User, board_id: int, query: str = "") -> str:
    client.force_login(person)
    response = client.get(board_page(board_id) + query)
    assert response.status_code == 200, response.status_code
    return response.content.decode()


def _subtasks_box(menu: str) -> str:
    found = re.search(r'<input [^>]*id="filter-subtasks"[^>]*>', menu)
    assert found is not None
    return found.group(0)


def _subtasks_chip(bar: str) -> str | None:
    found = re.search(r'<a [^>]*id="filter-chip-subtasks"[^>]*>', bar)
    return found.group(0) if found else None


def _clear_hrefs(html: str) -> list[str]:
    return re.findall(r'<a href="([^"]*)" data-filter-clear', html)


@pytest.mark.django_db
class TestOneFilterMenu:
    """K160, layout A: one Filter menu holds Hide subtasks and the labels."""

    def test_nothing_on_one_menu_no_badge_no_strip(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = BugsWithSubtask(workspace_id, _actor(person))

        html = _view(client, person, bugs.board_id)

        assert html.count("data-menu data-filter") == 1
        assert "data-view-menu" not in html and "data-view-chip" not in html
        menu = _filter_menu(html)
        assert menu.index(">Subtasks</legend>") < menu.index(">Labels</legend>")
        box = _subtasks_box(menu)
        assert " checked" not in box
        assert f'hx-get="{board_page(bugs.board_id)}?subtasks=hide"' in box
        assert 'aria-label="1 subtask"' in menu
        assert 'aria-label="Filter cards"' in html
        assert "rounded-full bg-accent" not in menu.split("</summary>", 1)[0]
        assert 'id="label-filter-bar"' in html and "Filtered by" not in html
        assert _clear_hrefs(html) == []
        assert f'data-task="{bugs.crash_log}"' in html

    def test_labels_only_count_one_and_the_box_keeps_them(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = BugsWithSubtask(workspace_id, _actor(person))

        html = _view(client, person, bugs.board_id, f"?labels={bugs.p0.id}")

        assert 'aria-label="Filter cards, 1 active"' in html
        assert f'hx-get="{board_page(bugs.board_id)}?subtasks=hide&amp;labels={bugs.p0.id}"' in (
            _subtasks_box(_filter_menu(html))
        )
        bar = _filter_bar(html)
        assert _subtasks_chip(bar) is None
        assert "Remove filter P0" in bar
        assert ">3</b> of 6 cards match any" in bar
        assert _clear_hrefs(html) == [f"{board_page(bugs.board_id)}"] * 2

    def test_subtasks_only_a_chip_and_the_hidden_note(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = BugsWithSubtask(workspace_id, _actor(person))

        html = _view(client, person, bugs.board_id, "?subtasks=hide")

        assert 'aria-label="Filter cards, 1 active"' in html
        assert f'data-hidden-subtask="{bugs.crash_log}"' in html
        box = _subtasks_box(_filter_menu(html))
        assert " checked" in box
        assert f'hx-get="{board_page(bugs.board_id)}"' in box
        assert f'hx-get="{board_page(bugs.board_id)}?subtasks=hide&amp;labels={bugs.p0.id}"' in (
            _filter_menu(html)
        )
        bar = _filter_bar(html)
        assert "Filtered by" in bar
        chip = _subtasks_chip(bar)
        assert chip is not None
        assert f'href="{board_page(bugs.board_id)}"' in chip
        assert 'aria-label="Show subtasks again"' in chip
        assert "1 subtask hidden" in bar
        assert "cards match any" not in bar
        assert _clear_hrefs(html) == [f"{board_page(bugs.board_id)}"] * 2

    def test_both_on_two_chips_each_removing_only_itself(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = BugsWithSubtask(workspace_id, _actor(person))

        html = _view(client, person, bugs.board_id, f"?subtasks=hide&labels={bugs.p0.id}")

        assert 'aria-label="Filter cards, 2 active"' in html
        summary = _filter_menu(html).split("</summary>", 1)[0]
        assert '<b class="rounded-full bg-accent' in summary and ">2</b>" in summary
        content = html.split('id="board-content"', 1)[1]
        assert "Crash" in content and "Webhook" in content
        assert f'data-hidden-subtask="{bugs.crash_log}"' in content
        assert "Login" not in content
        bar = _filter_bar(html)
        chip = _subtasks_chip(bar)
        assert chip is not None
        assert f'href="{board_page(bugs.board_id)}?labels={bugs.p0.id}"' in chip
        label_chip = bar.split('id="filter-chip-' + str(bugs.p0.id) + '"', 1)[1]
        assert f'href="{board_page(bugs.board_id)}?subtasks=hide"' in label_chip.split(">", 1)[0]
        assert bar.index("filter-chip-subtasks") < bar.index(f"filter-chip-{bugs.p0.id}")
        assert ">2</b> of 5 cards match any" in bar
        assert "1 subtask hidden" in bar
        assert _clear_hrefs(html) == [f"{board_page(bugs.board_id)}"] * 2
        assert (
            f'data-live-url="/b/{bugs.board_id}/live/?subtasks=hide&amp;labels={bugs.p0.id}"'
            in html
        )

    def test_the_live_poll_swaps_the_one_menu_and_the_one_strip(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = BugsWithSubtask(workspace_id, _actor(person))
        client.force_login(person)

        live = client.get(
            f"/b/{bugs.board_id}/live/",
            {"subtasks": "hide", "labels": str(bugs.p0.id), "v": "stale"},
        ).content.decode()

        assert (
            'id="board-filter" class="relative flex-none" data-menu data-filter hx-swap-oob' in live
        )
        assert 'id="label-filter-bar" hx-swap-oob="true"' in live
        assert "view-chip" not in live
        assert _subtasks_chip(_filter_bar(live)) is not None

    def test_without_js_the_form_lands_on_the_canonical_url(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = BugsWithSubtask(workspace_id, _actor(person))
        client.force_login(person)

        menu = _filter_menu(_view(client, person, bugs.board_id))
        # The form's own submit (no JS): one key per ticked box.
        response = client.get(
            board_page(bugs.board_id),
            {"subtasks": "hide", "labels": [str(bugs.p1.id), str(bugs.p0.id)]},
        )

        # htmx must not append these form values to a checkbox's own URL.
        assert 'hx-params="none"' in menu.split("<form", 1)[1].split(">", 1)[0]
        assert response.status_code == 302
        assert response["Location"] == (
            f"{board_page(bugs.board_id)}?subtasks=hide&labels={bugs.p0.id},{bugs.p1.id}"
        )

    def test_another_board_starts_with_no_filter(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = BugsWithSubtask(workspace_id, _actor(person))
        product, _ = _board(workspace_id, "Symban — Product")

        html = _view(client, person, bugs.board_id, f"?subtasks=hide&labels={bugs.p0.id}")

        assert f'href="{board_page(product)}"' in html
        assert f'href="{board_page(product)}?' not in html


@pytest.mark.django_db
class TestLabelListQuery:
    def test_the_board_page_pays_one_query_each_for_the_labels_and_the_fields(
        self, client: Client, person: User, workspace_id: int
    ) -> None:
        bugs = Bugs(workspace_id, _actor(person))

        with CaptureQueriesContext(connection) as cards:
            list_task_cards.execute(workspace_id, bugs.board_id)
        with CaptureQueriesContext(connection) as labeled:
            loaded = list_task_cards.with_labels(workspace_id, bugs.board_id)

        # The labels for the Filter menu, the fields for its "+ Add field filter".
        assert len(labeled) == len(cards) + 2
        assert [label.name for label in loaded.labels] == ["P0", "Android", "P1"]
        assert loaded.labels[0].id == bugs.p0.id


@pytest.mark.unit
def test_the_filter_popover_becomes_a_bottom_sheet_at_640px() -> None:
    css = (ROOT / "core/static/css/app.css").read_text()
    rule = css.split("#board-filter[open] .filter-panel", 1)[1].split("}", 1)[0]

    assert "position:fixed" in rule
    assert "bottom:0" in rule
    assert "max-height:85vh" in rule
