"""The open card's Fields section (K257.3): one editor per active field of
the board, saved through the same update_task use case as the MCP tool."""

import re
from typing import TYPE_CHECKING

import pytest
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._page_helpers import board_page
from apps.boards.domain.card_fields import FieldInput
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns, set_board_fields
from apps.mcp.tools import update_task as update_task_tool
from apps.tasks._activity_helpers import timeline
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task, get_task, list_card_fields
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

HTMX = {"HX-Request": "true"}
FIELDS = [
    FieldInput(name="Customer", type="text"),
    FieldInput(name="Notes", type="long_text"),
    FieldInput(name="PR link", type="url"),
    FieldInput(name="Deadline", type="date"),
    FieldInput(name="Estimate", type="number"),
    FieldInput(name="Risk", type="select", options=("Low", "High")),
]


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


def _board(person: User, fields: list[FieldInput]) -> int:
    workspace_id = person.membership.workspace_id
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    set_board_fields.execute(workspace_id, board.id, fields, actor=a_person())
    return board.id


def _task(person: User, board_id: int, title: str = "Call") -> int:
    workspace_id = person.membership.workspace_id
    column = list_columns.execute(workspace_id, board_id)[0]
    return create_task.execute(workspace_id, column.id, TaskData(title=title), actor=a_person()).id


@pytest.fixture
def task_id(person: User) -> int:
    return _task(person, _board(person, FIELDS))


def _modal(client: Client, task_id: int) -> str:
    response = client.get(f"/t/{task_id}/", headers=HTMX)
    assert response.status_code == 200
    return response.content.decode()


def _save(client: Client, task_id: int, key: str, value: str) -> "_MonkeyPatchedWSGIResponse":
    return client.post(f"/t/{task_id}/fields/", {"key": key, "value": value}, headers=HTMX)


def _field(html: str, key: str) -> str:
    """The markup of one field, from its wrapper to the next field's."""
    wrapper = f'<div id="card-field-{key}" data-card-field'
    assert wrapper in html, key
    start = html.index(wrapper)
    end = html.find("data-card-field", start + len(wrapper))
    return html[start : end if end != -1 else len(html)]


def _read(html: str, key: str) -> str:
    """The text of a field's read mode."""
    match = re.search(r"<div data-field-read[^>]*>(.*?)</div>", _field(html, key), re.S)
    assert match
    return re.sub(r"<[^>]+>", "", match.group(1)).strip()


def _values(person: User, task_id: int) -> dict[str, str]:
    fields = list_card_fields.execute(person.membership.workspace_id, task_id)
    return {f.spec.key: f.value for f in (*fields.rail, *fields.long) if f.value}


def _edited(task_id: int) -> list[tuple[Actor | None, dict[str, object]]]:
    return [(actor, payload) for kind, actor, _, payload in timeline(task_id) if kind == "edited"]


@pytest.mark.integration
@pytest.mark.django_db
class TestFieldsSection:
    def test_one_labelled_editor_per_field_type(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = _modal(client, task_id)

        editors = {
            "customer": r'<input id="card-field-customer-input" name="value" type="text"',
            "notes": r'<textarea id="card-field-notes-input" name="value"',
            "pr_link": r'<input id="card-field-pr_link-input" name="value" type="url"',
            "deadline": r'<input id="card-field-deadline-input" name="value" type="date"',
            "estimate": r'<input id="card-field-estimate-input" name="value" type="text" '
            r'inputmode="decimal"',
            "risk": r'<select id="card-field-risk-input" name="value"',
        }
        for key, editor in editors.items():
            assert re.search(editor, html), key
            assert f'<label for="card-field-{key}-input"' in html, key
        risk = html[html.index('id="card-field-risk-input"') :]
        assert re.search(
            r'<option value="" selected>Empty</option>\s*<option value="Low">Low</option>'
            r'\s*<option value="High">High</option>',
            risk,
        )

    def test_shows_the_stored_values(self, client: Client, person: User, task_id: int) -> None:
        client.force_login(person)
        _save(client, task_id, "deadline", "2026-11-28")
        _save(client, task_id, "risk", "high")
        _save(client, task_id, "notes", "Line 1\nLine 2")

        html = _modal(client, task_id)

        assert 'id="card-field-deadline-input" name="value" type="date" value="2026-11-28"' in html
        assert '<option value="High" selected>High</option>' in html
        assert re.search(r'id="card-field-notes-input"[^>]*>\nLine 1\nLine 2</textarea>', html)

    def test_every_field_opens_in_read_mode_with_an_edit_button(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        _save(client, task_id, "deadline", "2026-11-28")
        _save(client, task_id, "notes", "Line 1\nLine 2")

        html = _modal(client, task_id)

        for key, name in [
            ("customer", "Customer"),
            ("notes", "Notes"),
            ("pr_link", "PR link"),
            ("deadline", "Deadline"),
            ("estimate", "Estimate"),
            ("risk", "Risk"),
        ]:
            field = _field(html, key)
            assert (
                f'<button type="button" id="card-field-{key}-edit" data-field-edit '
                f'aria-label="Edit {name}"'
            ) in field, key
            assert re.search(r"<form [^>]*data-field-form[^>]* hidden>", field), key
            assert '<button type="submit"' in field and ">Save</button>" in field, key
            assert "data-field-cancel" in field and ">Cancel</button>" in field, key
        assert _read(html, "deadline") == "Nov 28, 2026"
        assert _read(html, "notes") == "Line 1\nLine 2"
        assert _read(html, "customer") == "Empty"

    def test_a_link_opens_in_a_new_tab(self, client: Client, person: User, task_id: int) -> None:
        client.force_login(person)
        _save(client, task_id, "pr_link", "https://github.com/o/r/pull/339")

        field = _field(_modal(client, task_id), "pr_link")

        assert re.search(
            r'<a href="https://github.com/o/r/pull/339" target="_blank" '
            r'rel="noopener noreferrer"[^>]*>PR #339 <span aria-hidden="true">↗</span>'
            r'<span class="sr-only"> \(opens in a new tab\)</span></a>',
            field,
        )

    def test_long_text_under_the_description_and_fields_before_comments_on_a_phone(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = _modal(client, task_id)

        description = html.index('id="task-description-field"')
        long_text = html.index('id="task-long-fields"')
        subtasks = html.index('id="task-subtasks"')
        assert description < long_text < subtasks
        # On a phone the columns dissolve and CSS order lays them out:
        # description and long text (order-1), Fields (order-2, before the
        # attachments), comments (order-3), the details rail (order-4).
        fields = re.search(r'<section id="task-fields" [^>]*class="([^"]*)"', html)
        comments = re.search(
            r'<section aria-labelledby="task-activity-title" class="([^"]*)"', html
        )
        assert fields and comments
        assert "order-2" in fields.group(1).split()
        assert "order-3" in comments.group(1).split()
        assert html.index('id="task-fields"') < html.index('id="attachments"')
        rail = html[html.index('id="task-fields"') : html.index('id="attachments"')]
        assert 'id="card-field-notes-input"' not in rail

    def test_the_board_loads_the_editor_script(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        board_id = get_task.execute(person.membership.workspace_id, task_id).board_id

        html = client.get(board_page(board_id)).content.decode()

        assert "tasks/card_field.js" in html

    def test_a_board_without_fields_shows_the_hint(self, client: Client, person: User) -> None:
        client.force_login(person)
        task_id = _task(person, _board(person, []))

        html = _modal(client, task_id)

        assert "This board has no fields. Add them in Board settings." in html
        assert 'id="task-long-fields"' in html
        assert "card-field-" not in html


@pytest.mark.integration
@pytest.mark.django_db
class TestSaveField:
    def test_saving_writes_the_same_entry_as_the_mcp_tool(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        board_id = get_task.execute(person.membership.workspace_id, task_id).board_id
        other = _task(person, board_id, "Other")
        agent = AgentFactory.create(board_id=board_id)

        response = _save(client, task_id, "deadline", "2026-11-28")
        update_task_tool.TOOL.handler(
            agent, {"task_id": other, "fields": {"deadline": "2026-11-28"}}
        )

        assert response.status_code == 200
        assert _edited(task_id) == [(Actor.person(person.pk), _edited(other)[0][1])]
        assert _edited(other)[0][1] == {
            "fields": ["card_field"],
            "card_field": {"key": "deadline", "name": "Deadline", "type": "date"},
            "cleared": False,
            "value": "2026-11-28",
        }
        assert _values(person, task_id) == {"deadline": "2026-11-28"}

    def test_the_answer_is_the_editor_again_with_the_status_and_the_new_entry(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = _save(client, task_id, "estimate", " 3.50 ").content.decode()

        assert html.lstrip().startswith('<div id="card-field-estimate" data-card-field')
        assert _read(html, "estimate") == "3.5"
        assert re.search(r"<form [^>]*data-field-form[^>]* hidden>", html)
        assert '<span class="text-xs font-medium text-ok" data-field-saved>Saved</span>' in html
        assert (
            'id="card-field-estimate-input" name="value" type="text" inputmode="decimal" value="3.5"'
            in html
        )
        assert '<span id="task-modal-status" hx-swap-oob="innerHTML">Estimate saved.</span>' in html
        assert '<ol id="task-timeline" hx-swap-oob="true"' in html
        new = re.findall(r'<li class="([^"]*)" id="entry-\d+"', html)
        assert new[-1].split() == ["tl-item", "tl-event", "tl-new"]
        assert all("tl-new" not in classes for classes in new[:-1])
        assert "set Estimate to 3.5" in html

    def test_an_empty_value_clears_it(self, client: Client, person: User, task_id: int) -> None:
        client.force_login(person)
        _save(client, task_id, "risk", "Low")

        html = _save(client, task_id, "risk", "").content.decode()

        assert _values(person, task_id) == {}
        assert '<option value="" selected>Empty</option>' in html
        assert "Risk cleared." in html
        assert '<span class="text-xs font-medium text-ok" data-field-saved>Cleared</span>' in html
        assert _read(html, "risk") == "Empty"

    def test_idempotent_saving_the_same_value_writes_no_entry(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        _save(client, task_id, "customer", "Acme")

        html = _save(client, task_id, "customer", " Acme ").content.decode()

        assert len(_edited(task_id)) == 1
        assert "tl-new" not in html

    def test_a_value_the_field_refuses_comes_back_inline(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = _save(client, task_id, "pr_link", "github.com/x")

        html = response.content.decode()
        assert response.status_code == 422
        assert (
            'value="github.com/x" aria-invalid="true" aria-describedby="card-field-pr_link-error"'
            in html
        )
        assert (
            '<p id="card-field-pr_link-error" class="text-xs font-medium text-err" role="alert">'
            "“PR link” takes an http(s) link.</p>"
        ) in html
        assert "task-timeline" not in html
        assert "data-field-saved" not in html
        # Still editing: the form shows, the read mode and Edit do not.
        assert re.search(r"<form [^>]*data-field-form[^>]*>", html)
        assert not re.search(r"<form [^>]*data-field-form[^>]* hidden>", html)
        assert re.search(r"<div data-field-read hidden", html)
        assert re.search(r'id="card-field-pr_link-edit"[^>]* hidden', html)
        assert _edited(task_id) == []

    def test_a_key_the_board_does_not_have_is_refused(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = _save(client, task_id, "nope", "x")

        assert response.status_code == 422
        assert (
            response.content.decode()
            == "This board has no field “nope”. get_board lists its fields."
        )

    def test_without_js_back_to_the_card_with_a_flash(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/fields/", {"key": "deadline", "value": "28/11"})

        assert response.status_code == 302
        assert response["Location"] == f"/t/{task_id}/"
        assert [str(m) for m in get_messages(response.wsgi_request)] == [
            "“Deadline” takes a date as YYYY-MM-DD."
        ]

    def test_a_task_of_another_workspace_is_404(self, client: Client, task_id: int) -> None:
        client.force_login(MembershipFactory.create().user)

        assert _save(client, task_id, "customer", "Acme").status_code == 404
        assert _edited(task_id) == []

    def test_a_post_without_a_key_is_a_bad_request(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/fields/", {"value": "x"}, headers=HTMX)

        assert response.status_code == 400
