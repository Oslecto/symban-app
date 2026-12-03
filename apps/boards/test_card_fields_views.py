"""Settings, Card fields (K257.1, K409.1): every edit sends the board's whole
field list through set_board_fields, the use case behind the MCP
update_board(fields=[...])."""

import html

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.boards.domain.card_fields import FieldInput, FieldSpec, FieldType
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_board_fields, set_board_fields
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

DEADLINE = FieldInput(name="Deadline", type="date", on_card=True)
RISK = FieldInput(name="Risk", type="select", options=("Low", "High"))
NOTES = FieldInput(name="Notes", type="long_text")


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def _board(person: User, *fields: FieldInput) -> int:
    workspace_id = person.membership.workspace_id
    board_id = create_board.execute(workspace_id, BoardData(name="Sales")).id
    set_board_fields.execute(workspace_id, board_id, list(fields))
    return board_id


def _keys(person: User, board_id: int) -> list[str]:
    fields = list_board_fields.execute(person.membership.workspace_id, board_id)
    return [field.key for field in fields]


@pytest.mark.integration
@pytest.mark.django_db
class TestCardFieldsSection:
    def test_lists_the_fields_with_their_type_and_options(
        self, client: Client, person: User
    ) -> None:
        board_id = _board(person, DEADLINE, RISK)
        client.force_login(person)

        page = client.get(f"/b/{board_id}/settings/fields/").content.decode()

        assert 'id="board-settings-fields-heading"' in page
        assert '<b class="font-semibold text-text">Deadline</b>' in page
        assert "Date" in page
        assert "Select · Low, High" in page
        assert "1 of 3 show on the card." in page
        assert f'action="/b/{board_id}/settings/fields/"' in page

    def test_a_board_without_fields_says_so(self, client: Client, person: User) -> None:
        board_id = _board(person)
        client.force_login(person)

        page = client.get(f"/b/{board_id}/settings/fields/").content.decode()

        assert "No fields yet." in page

    def test_a_long_text_field_cannot_be_put_on_the_card(
        self, client: Client, person: User
    ) -> None:
        board_id = _board(person, NOTES)
        client.force_login(person)

        page = client.get(f"/b/{board_id}/settings/fields/").content.decode()

        assert "Long text never shows on the card" in page


@pytest.mark.integration
@pytest.mark.django_db
class TestAddField:
    def test_adds_a_field_at_the_end(self, client: Client, person: User) -> None:
        board_id = _board(person, DEADLINE)
        client.force_login(person)

        response = client.post(
            f"/b/{board_id}/settings/fields/",
            {"name": "Risk", "type": "select", "options": " Low, High ,"},
        )

        assert response.status_code == 302
        assert response["Location"] == f"/b/{board_id}/settings/fields/"
        assert list_board_fields.execute(person.membership.workspace_id, board_id)[1] == (
            FieldSpec(key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "High"))
        )

    def test_a_name_without_latin_letters_gets_a_key(self, client: Client, person: User) -> None:
        board_id = _board(person)
        client.force_login(person)

        response = client.post(f"/b/{board_id}/settings/fields/", {"name": "期限", "type": "date"})

        assert response.status_code == 302
        assert list_board_fields.execute(person.membership.workspace_id, board_id) == (
            FieldSpec(key="field_59f0bf47", name="期限", type=FieldType.DATE),
        )

    def test_options_of_another_type_are_ignored(self, client: Client, person: User) -> None:
        board_id = _board(person)
        client.force_login(person)

        client.post(
            f"/b/{board_id}/settings/fields/", {"name": "Due", "type": "date", "options": "x"}
        )

        assert list_board_fields.execute(person.membership.workspace_id, board_id) == (
            FieldSpec(key="due", name="Due", type=FieldType.DATE),
        )

    @pytest.mark.parametrize(
        ("data", "error"),
        [
            ({"name": " ", "type": "text"}, "Field name is required."),
            (
                {"name": "Risk", "type": "select", "options": ""},
                "Give the field “Risk” 1 to 20 options.",
            ),
            ({"name": "deadline", "type": "text"}, "Two fields are named “deadline”."),
        ],
    )
    def test_an_invalid_field_comes_back_under_the_form(
        self, client: Client, person: User, data: dict[str, str], error: str
    ) -> None:
        board_id = _board(person, DEADLINE)
        client.force_login(person)

        response = client.post(f"/b/{board_id}/settings/fields/", data)

        assert response.status_code == 422
        page = response.content.decode()
        assert f'role="alert">{html.escape(error)}</p>' in page
        assert f'value="{html.escape(data["name"])}"' in page
        assert _keys(person, board_id) == ["deadline"]

    def test_a_board_of_another_workspace_is_not_found(self, client: Client, person: User) -> None:
        stranger = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        theirs = _board(stranger)
        client.force_login(person)

        response = client.post(f"/b/{theirs}/settings/fields/", {"name": "Due", "type": "date"})

        assert response.status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestEditField:
    @pytest.mark.parametrize(
        ("key", "action", "keys"),
        [
            ("risk", "up", ["risk", "deadline", "notes"]),
            ("risk", "down", ["deadline", "notes", "risk"]),
            ("risk", "remove", ["deadline", "notes"]),
        ],
    )
    def test_moves_or_removes_a_field(
        self, client: Client, person: User, key: str, action: str, keys: list[str]
    ) -> None:
        board_id = _board(person, DEADLINE, RISK, NOTES)
        client.force_login(person)

        response = client.post(f"/b/{board_id}/settings/fields/{key}/", {"action": action})

        assert response.status_code == 302
        assert response["Location"] == f"/b/{board_id}/settings/fields/"
        assert _keys(person, board_id) == keys

    def test_puts_a_field_on_and_off_the_card(self, client: Client, person: User) -> None:
        board_id = _board(person, DEADLINE, RISK)
        client.force_login(person)

        client.post(f"/b/{board_id}/settings/fields/risk/", {"action": "on_card"})
        client.post(f"/b/{board_id}/settings/fields/deadline/", {"action": "off_card"})

        fields = list_board_fields.execute(person.membership.workspace_id, board_id)
        assert [(field.key, field.on_card) for field in fields] == [
            ("deadline", False),
            ("risk", True),
        ]

    def test_a_fourth_field_on_the_card_is_refused_with_a_message(
        self, client: Client, person: User
    ) -> None:
        fields = [FieldInput(name=f"F{n}", type="text", on_card=n < 3) for n in range(4)]
        board_id = _board(person, *fields)
        client.force_login(person)

        response = client.post(
            f"/b/{board_id}/settings/fields/f3/", {"action": "on_card"}, follow=True
        )

        assert "Up to 3 fields show on the card." in response.content.decode()
        assert [
            f.on_card for f in list_board_fields.execute(person.membership.workspace_id, board_id)
        ] == [True, True, True, False]

    def test_an_unknown_key_or_action_is_not_found(self, client: Client, person: User) -> None:
        board_id = _board(person, DEADLINE)
        client.force_login(person)

        assert (
            client.post(f"/b/{board_id}/settings/fields/nope/", {"action": "up"}).status_code == 404
        )
        assert (
            client.post(f"/b/{board_id}/settings/fields/deadline/", {"action": "x"}).status_code
            == 400
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestAddRemovedFieldWithAnotherType:
    """K444: a field removed to be made again, same name, another type."""

    def test_asks_to_confirm_dropping_the_old_values(self, client: Client, person: User) -> None:
        board_id = _board(person, FieldInput(name="MR", type="text"))
        client.force_login(person)
        client.post(f"/b/{board_id}/settings/fields/mr/", {"action": "remove"})

        response = client.post(f"/b/{board_id}/settings/fields/", {"name": "MR", "type": "url"})

        assert response.status_code == 422
        page = response.content.decode()
        warning = "“MR” was a text field; its old values will be dropped."
        assert f'role="alert">{html.escape(warning)}' in page
        assert 'name="drop_old_values" value="1"' in page
        assert '<input type="hidden" name="type" value="url">' in page
        assert _keys(person, board_id) == []

    def test_confirmed_it_comes_back_with_the_new_type(self, client: Client, person: User) -> None:
        board_id = _board(person, FieldInput(name="MR", type="text"))
        client.force_login(person)
        client.post(f"/b/{board_id}/settings/fields/mr/", {"action": "remove"})

        response = client.post(
            f"/b/{board_id}/settings/fields/",
            {"name": "MR", "type": "url", "drop_old_values": "1"},
        )

        assert response.status_code == 302
        assert list_board_fields.execute(person.membership.workspace_id, board_id) == (
            FieldSpec(key="mr", name="MR", type=FieldType.URL),
        )

    def test_an_active_field_keeps_its_type(self, client: Client, person: User) -> None:
        board_id = _board(person, FieldInput(name="MR", type="text"))
        client.force_login(person)

        response = client.post(
            f"/b/{board_id}/settings/fields/",
            {"name": "mr", "type": "url", "drop_old_values": "1"},
        )

        assert response.status_code == 422
        assert "Two fields are named “mr”." in html.unescape(response.content.decode())
        assert list_board_fields.execute(person.membership.workspace_id, board_id) == (
            FieldSpec(key="mr", name="MR", type=FieldType.TEXT),
        )
