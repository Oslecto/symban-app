"""Card field chips on the board card (K257.4)."""

import re
from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from apps.boards._page_helpers import board_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks._field_chip_helpers import DEADLINE, NOTES, PR_LINK, RISK, fill, with_fields
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def workspace_id(person: User) -> int:
    return person.membership.workspace_id


@pytest.fixture
def board_id(workspace_id: int) -> int:
    board_id = create_board.execute(workspace_id, BoardData(name="Symban")).id
    with_fields(workspace_id, board_id, DEADLINE, NOTES, PR_LINK, RISK)
    return board_id


def _task(workspace_id: int, board_id: int, title: str) -> int:
    column_id = list_columns.execute(workspace_id, board_id)[0].id
    return create_task.execute(workspace_id, column_id, TaskData(title=title), actor=a_person()).id


def _card(client: Client, person: User, board_id: int, task_id: int) -> str:
    client.force_login(person)
    html = client.get(board_page(board_id)).content.decode()
    start = html.index(f'id="board-card-{task_id}"')
    return html[html.rindex("<article", 0, start) : html.index("</article>", start)]


def _chips(card: str) -> list[tuple[str, str, str]]:
    """(key, class, visible text) of each chip, in order."""
    return [
        (key, " ".join(cls.split()), text)
        for key, cls, text in re.findall(
            r'data-field-chip="(\w+)"[^>]*class="([^"]*)".*?<span>([^<]*)</span>', card, re.S
        )
    ]


@pytest.mark.integration
@pytest.mark.django_db
class TestFieldChipsOnTheBoard:
    def test_a_card_shows_its_on_card_values_as_chips_in_field_order(
        self, client: Client, person: User, workspace_id: int, board_id: int
    ) -> None:
        task_id = _task(workspace_id, board_id, "Ship")
        tomorrow = timezone.localdate() + timedelta(days=1)
        fill(
            workspace_id,
            task_id,
            {
                "risk": "High",
                "notes": "Not on the card",
                "pr_link": "https://github.com/Oslecto/symban-app/pull/331",
                "deadline": tomorrow.isoformat(),
            },
        )

        card = _card(client, person, board_id, task_id)

        day = f"{tomorrow:%b} {tomorrow.day}"
        assert _chips(card) == [
            ("deadline", "field-chip field-chip-soon", day),
            ("pr_link", "field-chip chip-link", "PR #331"),
            ("risk", "label", "High"),
        ]
        assert 'style="--c: var(--label-amber)"' in card
        assert "Not on the card" not in card
        assert (
            f'<span class="sr-only">. Fields: Deadline due tomorrow, {day}; '
            "PR link PR #331; Risk High</span>"
        ) in card

    def test_a_url_chip_is_a_link_that_opens_in_a_new_tab(
        self, client: Client, person: User, workspace_id: int, board_id: int
    ) -> None:
        task_id = _task(workspace_id, board_id, "Ship")
        fill(
            workspace_id,
            task_id,
            {"pr_link": "https://github.com/Oslecto/symban-app/pull/331", "risk": "High"},
        )

        card = _card(client, person, board_id, task_id)

        link = re.search(r"<a [^>]*data-field-chip=\"pr_link\"[^>]*>", card)
        assert link is not None
        assert link.group(0) == (
            '<a href="https://github.com/Oslecto/symban-app/pull/331" target="_blank" '
            'rel="noopener noreferrer" draggable="false" data-field-chip="pr_link" '
            'data-field-chip-value=":PR #331 https://github.com/Oslecto/symban-app/pull/331" '
            'class="field-chip chip-link" aria-label="PR link PR #331, opens in a new tab">'
        )
        # The link is focusable, so the row is not hidden from screen
        # readers; each plain chip is, the title link says it already.
        assert '<p class="field-chips" data-field-chips>' in card
        assert '<span data-field-chip="risk" data-field-chip-value="High" class="label" ' in card
        assert re.search(r'<span data-field-chip="risk"[^>]*aria-hidden="true"', card)

    def test_a_link_chip_escapes_its_url(
        self, client: Client, person: User, workspace_id: int, board_id: int
    ) -> None:
        task_id = _task(workspace_id, board_id, "Odd")
        fill(workspace_id, task_id, {"pr_link": 'https://example.com/a"onclick="x()<b>'})

        card = _card(client, person, board_id, task_id)

        assert 'href="https://example.com/a&quot;onclick=&quot;x()&lt;b&gt;"' in card
        assert 'onclick="x()' not in card

    def test_a_plain_chip_stays_hidden_from_screen_readers(
        self, client: Client, person: User, workspace_id: int, board_id: int
    ) -> None:
        task_id = _task(workspace_id, board_id, "Late")
        fill(workspace_id, task_id, {"deadline": "2020-01-02"})

        card = _card(client, person, board_id, task_id)

        assert re.search(r'<span data-field-chip="deadline"[^>]*aria-hidden="true"', card)
        assert "<a " not in card.split("data-field-chips", 1)[1].split("</p>", 1)[0]

    def test_an_overdue_date_turns_red(
        self, client: Client, person: User, workspace_id: int, board_id: int
    ) -> None:
        task_id = _task(workspace_id, board_id, "Late")
        fill(workspace_id, task_id, {"deadline": "2020-01-02"})

        card = _card(client, person, board_id, task_id)

        assert _chips(card) == [("deadline", "field-chip field-chip-overdue", "Jan 2, 2020")]
        assert "Fields: Deadline overdue by" in card

    def test_a_card_without_values_shows_no_chip_row(
        self, client: Client, person: User, workspace_id: int, board_id: int
    ) -> None:
        task_id = _task(workspace_id, board_id, "Empty")
        fill(workspace_id, task_id, {"notes": "Only off the card"})

        card = _card(client, person, board_id, task_id)

        assert "data-field-chips" not in card
        assert "Fields:" not in card
