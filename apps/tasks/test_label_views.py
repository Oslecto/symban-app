"""Labels on the open card (K158.2). The UI says Labels; the use cases say tag."""

import re

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.boards._page_helpers import board_page
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.tags import TagData
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import add_tag, create_tag, create_task, get_task, list_tags
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person

HTMX = {"HX-Request": "true"}


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def workspace_id(person: User) -> int:
    return person.membership.workspace_id


@pytest.fixture
def board_id(person: User, workspace_id: int) -> int:
    return create_board.execute(workspace_id, BoardData(name="Symban — Bugs")).id


@pytest.fixture
def task_id(person: User, workspace_id: int, board_id: int) -> int:
    column_id = list_columns.execute(workspace_id, board_id)[0].id
    return create_task.execute(
        workspace_id, column_id, TaskData(title="Card drag"), actor=a_person()
    ).id


def _actor(person: User) -> Actor:
    return Actor.person(person.id)


def modal(client: Client, task_id: int) -> str:
    response = client.get(f"/t/{task_id}/", headers=HTMX)
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.integration
@pytest.mark.django_db
class TestLabelStates:
    def test_a_card_without_labels_offers_them_only_in_the_rail(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        assert "Add to card" in html
        assert 'id="labels-rail"' in html
        assert 'id="task-labels-title"' not in html
        assert 'id="label-add"' not in html

    def test_a_labeled_card_shows_pills_under_the_title_and_on_the_board(
        self, client: Client, person: User, workspace_id: int, board_id: int, task_id: int
    ) -> None:
        actor = _actor(person)
        p1 = create_tag.execute(workspace_id, board_id, "P1", "orange", actor=actor)
        android = create_tag.execute(workspace_id, board_id, "Android", "green", actor=actor)
        add_tag.execute(workspace_id, task_id, p1.id, actor=actor)
        add_tag.execute(workspace_id, task_id, android.id, actor=actor)
        client.force_login(person)

        html = modal(client, task_id)
        board = client.get(board_page(board_id)).content.decode()

        assert 'id="task-labels-title"' in html
        assert 'id="label-add"' in html
        assert 'id="labels-rail"' in html
        assert 'style="--c: var(--label-orange)"' in html
        assert 'style="--c: var(--label-green)"' in html
        assert html.index("task-labels-title") < html.index("task-description")
        assert board.index('style="--c: var(--label-orange)"') < board.index(">Card drag")
        assert "Labels: P1, Android" in board


@pytest.mark.integration
@pytest.mark.django_db
class TestLabelPopover:
    def test_a_member_creates_a_label_and_it_is_added_to_the_card(
        self, client: Client, person: User, workspace_id: int, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)

        opened = client.get(f"/t/{task_id}/labels/new/", headers=HTMX)
        created = client.post(
            f"/t/{task_id}/labels/",
            {"name": "  Regression  ", "color": "pink"},
            headers=HTMX,
        )

        assert opened.status_code == 200
        assert 'value="violet"' in opened.content.decode()
        assert created.status_code == 200
        html = created.content.decode()
        assert "Created “Regression” and added it to this card." in html
        assert 'id="task-labels"' in html and "hx-swap-oob" in html
        assert f'id="board-card-{task_id}"' in html
        assert (
            'id="label-check-' in html and "autofocus" in html.split('id="label-check-', 1)[1][:80]
        )
        tags = get_task.execute(workspace_id, task_id).tags
        assert tags == (TagData(id=tags[0].id, name="Regression", color="pink"),)
        assert [tag.name for tag in list_tags.execute(workspace_id, board_id)] == ["Regression"]

    def test_an_empty_name_and_a_duplicate_stay_on_the_form(
        self, client: Client, person: User, workspace_id: int, board_id: int, task_id: int
    ) -> None:
        create_tag.execute(workspace_id, board_id, "P0", "red", actor=_actor(person))
        client.force_login(person)

        empty = client.post(f"/t/{task_id}/labels/", {"name": "   ", "color": "pink"}, headers=HTMX)
        duplicate = client.post(
            f"/t/{task_id}/labels/", {"name": "p0", "color": "pink"}, headers=HTMX
        )

        assert empty.status_code == 422
        empty_html = empty.content.decode()
        assert "Enter a name for the label." in empty_html
        assert 'aria-invalid="true"' in empty_html
        assert 'aria-describedby="label-name-error label-name-hint"' in empty_html
        assert duplicate.status_code == 422
        assert "A label with this name already exists on this board." in duplicate.content.decode()
        assert get_task.execute(workspace_id, task_id).tags == ()

    def test_attach_and_detach_update_the_card_without_a_reload(
        self, client: Client, person: User, workspace_id: int, board_id: int, task_id: int
    ) -> None:
        tag = create_tag.execute(workspace_id, board_id, "P0", "red", actor=_actor(person))
        client.force_login(person)

        listed = client.get(f"/t/{task_id}/labels/", headers=HTMX)
        added = client.post(
            f"/t/{task_id}/labels/{tag.id}/toggle/", {"attached": "1"}, headers=HTMX
        )

        list_html = listed.content.decode()
        assert listed.status_code == 200
        assert "Search labels" in list_html
        assert "LABELS ON SYMBAN — BUGS" in list_html.upper() or "Symban — Bugs" in list_html
        assert 'aria-label="Edit label P0"' in list_html
        assert "Create a new label" in list_html
        assert added.status_code == 200
        assert "Added “P0”." in added.content.decode()
        assert get_task.execute(workspace_id, task_id).tags == (
            TagData(id=tag.id, name="P0", color="red"),
        )

        removed = client.post(
            f"/t/{task_id}/labels/{tag.id}/toggle/", {"attached": "0"}, headers=HTMX
        )
        assert removed.status_code == 200
        removed_html = removed.content.decode()
        assert "Removed “P0”." in removed_html
        assert 'data-return-focus="labels-rail"' in removed_html
        assert 'id="task-labels-title"' not in removed_html
        assert get_task.execute(workspace_id, task_id).tags == ()

    def test_delete_confirms_the_card_count_and_removes_the_label_everywhere(
        self, client: Client, person: User, workspace_id: int, board_id: int, task_id: int
    ) -> None:
        actor = _actor(person)
        tag = create_tag.execute(workspace_id, board_id, "P1", "orange", actor=actor)
        add_tag.execute(workspace_id, task_id, tag.id, actor=actor)
        column_id = list_columns.execute(workspace_id, board_id)[0].id
        other = create_task.execute(
            workspace_id, column_id, TaskData(title="Other"), actor=a_person()
        )
        add_tag.execute(workspace_id, other.id, tag.id, actor=actor)
        client.force_login(person)

        confirm = client.get(f"/t/{task_id}/labels/{tag.id}/delete/", headers=HTMX)
        deleted = client.post(f"/t/{task_id}/labels/{tag.id}/delete/", headers=HTMX)

        confirm_html = confirm.content.decode()
        assert confirm.status_code == 200
        assert 'role="alertdialog"' in confirm_html
        assert "Delete label “P1”?" in confirm_html
        assert "This label is on 2 cards." in confirm_html
        assert "This can't be undone." in confirm_html
        assert deleted.status_code == 200
        assert "Deleted “P1” from 2 cards." in deleted.content.decode()
        assert "labels-changed" in deleted.headers.get("HX-Trigger", "")
        assert list_tags.execute(workspace_id, board_id) == []
        assert get_task.execute(workspace_id, task_id).tags == ()
        assert get_task.execute(workspace_id, other.id).tags == ()

    def test_rename_applies_on_the_card_and_asks_the_board_to_refresh(
        self, client: Client, person: User, workspace_id: int, board_id: int, task_id: int
    ) -> None:
        actor = _actor(person)
        tag = create_tag.execute(workspace_id, board_id, "P1", "orange", actor=actor)
        add_tag.execute(workspace_id, task_id, tag.id, actor=actor)
        client.force_login(person)

        saved = client.post(
            f"/t/{task_id}/labels/{tag.id}/",
            {"name": "P1 High", "color": "orange"},
            headers=HTMX,
        )

        assert saved.status_code == 200
        assert "Renamed “P1” to “P1 High”." in saved.content.decode()
        assert "labels-changed" in saved.headers.get("HX-Trigger", "")
        assert get_task.execute(workspace_id, task_id).tags == (
            TagData(id=tag.id, name="P1 High", color="orange"),
        )

    def test_another_boards_tag_and_another_workspace_are_not_editable(
        self, client: Client, person: User, workspace_id: int, board_id: int, task_id: int
    ) -> None:
        actor = _actor(person)
        product = create_board.execute(workspace_id, BoardData(name="Symban — Product"))
        foreign = create_tag.execute(workspace_id, product.id, "Q4", "indigo", actor=actor)
        theirs = TaskFactory.create(title="Secret")
        client.force_login(person)

        listed = client.get(f"/t/{task_id}/labels/", headers=HTMX)
        toggled = client.post(
            f"/t/{task_id}/labels/{foreign.id}/toggle/", {"attached": "1"}, headers=HTMX
        )
        other_workspace = client.get(f"/t/{theirs.id}/labels/", headers=HTMX)

        # As a word: a CSRF token on the page can hold "Q4" by chance (K170).
        assert re.search(r"\bQ4\b", listed.content.decode()) is None
        assert toggled.status_code == 404
        assert get_task.execute(workspace_id, task_id).tags == ()
        assert other_workspace.status_code == 404

    def test_the_card_and_board_caps_use_the_design_sentences(
        self, client: Client, person: User, workspace_id: int, board_id: int, task_id: int
    ) -> None:
        actor = _actor(person)
        for number in range(20):
            tag = create_tag.execute(workspace_id, board_id, f"L{number}", "violet", actor=actor)
            add_tag.execute(workspace_id, task_id, tag.id, actor=actor)
        extra = create_tag.execute(workspace_id, board_id, "Extra", "red", actor=actor)
        client.force_login(person)

        over_card = client.post(
            f"/t/{task_id}/labels/{extra.id}/toggle/", {"attached": "1"}, headers=HTMX
        )
        for number in range(21, 50):
            create_tag.execute(workspace_id, board_id, f"B{number}", "slate", actor=actor)
        # This card is already full, so the board cap is read from a card
        # that still has room.
        column_id = list_columns.execute(workspace_id, board_id)[0].id
        open_card = create_task.execute(
            workspace_id, column_id, TaskData(title="Room"), actor=a_person()
        )
        over_board = client.post(
            f"/t/{open_card.id}/labels/", {"name": "One more", "color": "teal"}, headers=HTMX
        )

        assert over_card.status_code == 422
        assert "A card can have up to 20 labels." in over_card.content.decode()
        assert over_board.status_code == 422
        assert "This board already has 50 labels." in over_board.content.decode()
        assert "One more" in over_board.content.decode()
        assert all(tag.name != "One more" for tag in list_tags.execute(workspace_id, board_id))

    def test_creating_past_twenty_leaves_no_label_and_spares_the_board_card(
        self, client: Client, person: User, workspace_id: int, board_id: int, task_id: int
    ) -> None:
        actor = _actor(person)
        for number in range(20):
            tag = create_tag.execute(workspace_id, board_id, f"L{number}", "violet", actor=actor)
            add_tag.execute(workspace_id, task_id, tag.id, actor=actor)
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/labels/", {"name": "Overflow", "color": "teal"}, headers=HTMX
        )

        html = response.content.decode()
        sentence = "A card can have up to 20 labels."
        assert response.status_code == 422
        assert sentence in html
        assert 'aria-invalid="true"' in html
        assert f'id="board-card-{task_id}"' not in html
        assert len(get_task.execute(workspace_id, task_id).tags) == 20
        assert all(tag.name != "Overflow" for tag in list_tags.execute(workspace_id, board_id))
