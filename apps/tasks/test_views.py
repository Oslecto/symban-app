import json
import re
import uuid
from html import unescape
from html.parser import HTMLParser
from typing import TYPE_CHECKING

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse
from django.utils.timezone import localtime

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent, generate_agent_token, issue_workspace_token
from apps.boards._page_helpers import board_page, card_page
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.usecases import create_board, list_columns, reorder_columns, set_column_trigger
from apps.dispatches.usecases import list_deliveries
from apps.integrations.factories import IntegrationFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools import get_approval_request as get_approval_request_tool
from apps.mcp.tools import get_task as get_task_tool
from apps.mcp.tools import list_activity as list_activity_tool
from apps.mcp.tools import request_approval as request_approval_tool
from apps.mcp.tools import set_agent_status as set_agent_status_tool
from apps.tasks._activity_helpers import timeline
from apps.tasks._attachment_helpers import MP3, MP4, PNG
from apps.tasks._stalled_helpers import newest_entry_at, status_changed_at
from apps.tasks.domain.attachments import UI_MAX_BYTES, AttachmentInfo
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import (
    add_attachment,
    add_comment,
    answer_approval,
    archive_task,
    assign_task,
    create_task,
    get_approval_request,
    get_task,
    get_task_card,
    list_activity,
    list_attachments,
    list_tasks,
    move_task,
    remove_attachment,
    request_approval,
    set_agent_status,
    set_task_dependencies,
    set_task_parent,
    update_task,
)
from apps.tasks.usecases._agent_status import change_agent_status
from apps.tasks.views import MAX_UPLOAD_REQUEST_BYTES
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

HTMX = {"HX-Request": "true"}
# K164: the modal's wait box posts with htmx into its own slot.
IN_MODAL = {**HTMX, "HX-Target": "task-wait-slot"}


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def board_id(person: User) -> int:
    return create_board.execute(person.membership.workspace_id, BoardData(name="Sales")).id


def todo_id(person: User, board_id: int) -> int:
    return list_columns.execute(person.membership.workspace_id, board_id)[0].id


def titles(person: User, board_id: int) -> list[str]:
    return [t.title for t in list_tasks.execute(person.membership.workspace_id, board_id)]


@pytest.mark.integration
@pytest.mark.django_db
class TestAddTask:
    def test_creates_the_task_and_appends_its_card(
        self, client: Client, person: User, board_id: int
    ) -> None:
        column_id = todo_id(person, board_id)
        client.force_login(person)

        response = client.post(f"/c/{column_id}/tasks/", {"title": " Call  Acme "}, headers=HTMX)

        assert response.status_code == 200
        assert titles(person, board_id) == ["Call Acme"]
        html = response.content.decode()
        assert f'hx-swap-oob="beforeend:#cards-{column_id}"' in html
        assert ">S1</span> <a href" in html
        assert 'class="card-link rounded-sm hover:underline">Call Acme</a>' in html
        assert f'<span id="count-{column_id}" hx-swap-oob="true"' in html
        assert 'name="title" value=""' in html
        # K83: add_task.js closes the form and focuses '+ Add task' when it
        # sees data-task-created; autofocus would pull focus back into it.
        assert "data-task-created" in html
        assert "autofocus" not in html

    def test_the_signed_in_person_is_who_created_it(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        client.post(f"/c/{todo_id(person, board_id)}/tasks/", {"title": "Call"}, headers=HTMX)

        task_id = list_tasks.execute(person.membership.workspace_id, board_id)[0].id
        assert [entry[:2] for entry in timeline(task_id)] == [("created", Actor.person(person.id))]

    def test_rejects_an_empty_title_and_keeps_the_form(
        self, client: Client, person: User, board_id: int
    ) -> None:
        column_id = todo_id(person, board_id)
        client.force_login(person)

        response = client.post(f"/c/{column_id}/tasks/", {"title": "   "}, headers=HTMX)

        assert response.status_code == 422
        assert titles(person, board_id) == []
        html = response.content.decode()
        assert "Task title is required." in html
        assert 'aria-invalid="true"' in html
        assert "hx-swap-oob" not in html
        assert "data-task-created" not in html

    def test_another_workspace_column_is_404(self, client: Client, person: User) -> None:
        theirs_ws = WorkspaceFactory.create().id
        theirs = create_board.execute(theirs_ws, BoardData(name="Secret"))
        column_id = list_columns.execute(theirs_ws, theirs.id)[0].id
        client.force_login(person)

        response = client.post(f"/c/{column_id}/tasks/", {"title": "Sneaky"}, headers=HTMX)

        assert response.status_code == 404
        assert list_tasks.execute(theirs_ws, theirs.id) == []

    def test_without_htmx_redirects_back_to_the_board(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/c/{todo_id(person, board_id)}/tasks/", {"title": "Call Acme"})

        # `/boards/` reopens the board the person was on (the last one opened).
        assert response.status_code == 302
        assert response["Location"] == "/boards/"
        assert titles(person, board_id) == ["Call Acme"]

    def test_without_htmx_an_error_is_flashed_on_the_board(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/c/{todo_id(person, board_id)}/tasks/", {"title": ""}, follow=True)

        assert response.redirect_chain == [("/boards/", 302), (f"{board_page(board_id)}", 302)]
        assert b"Task title is required." in response.content

    def test_get_is_not_allowed(self, client: Client, person: User, board_id: int) -> None:
        client.force_login(person)

        assert client.get(f"/c/{todo_id(person, board_id)}/tasks/").status_code == 405

    def test_board_offers_add_task_in_every_column(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        for column in list_columns.execute(person.membership.workspace_id, board_id):
            assert f'hx-post="/c/{column.id}/tasks/"' in html
        assert html.count("+ Add task") == 3
        # K83: each form has a Cancel next to Add task (shown only with JS).
        assert html.count('<button type="button" data-add-task-cancel') == 3


@pytest.fixture
def task_id(person: User, board_id: int) -> int:
    workspace_id = person.membership.workspace_id
    return create_task.execute(
        workspace_id, todo_id(person, board_id), TaskData(title="Call"), actor=a_person()
    ).id


def modal(client: Client, task_id: int) -> str:
    """The task modal alone, as a card click loads it (htmx)."""
    response = client.get(f"/t/{task_id}/", headers=HTMX)
    assert response.status_code == 200
    return response.content.decode()


def _assignee_row(html: str, name: str) -> str:
    """The modal's Assignees row of `name`, up to its Remove button."""
    section = html[html.index('<section id="assignees"') :]
    row = section[: section.index(f'aria-label="Remove {name}"')]
    return row[row.rindex("<li ") :]


def assignees_of(person: User, task_id: int) -> list[Actor]:
    card = get_task_card.execute(person.membership.workspace_id, task_id)
    return [assignee.actor for assignee in card.assignees]


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskModal:
    def test_shows_assignees_and_offers_the_others(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        sdr = AgentFactory.create(workspace_id=workspace_id, name="SDR Agent")
        coder = AgentFactory.create(workspace_id=workspace_id, name="Code Agent")
        AgentFactory.create(name="Their Agent")
        assign_task.execute(workspace_id, task_id, Actor.agent(sdr.id), actor=Actor.agent(sdr.id))
        set_agent_status.execute(Actor.agent(sdr.id), task_id, AgentStatus.WORKING)
        client.force_login(person)

        html = modal(client, task_id)

        assert "<html" not in html
        assert re.search(r'<dialog [^>]*aria-labelledby="task-modal-key task-modal-title"', html)
        assert re.search(
            r'<h2 id="task-modal-title"[^>]*><button[^>]*>Call</button></h2>',
            html,
        )
        assert 'aria-label="Remove SDR Agent"' in html
        assert f'name="assignee" value="agent:{sdr.id}"' in html
        assert "working" in html
        assert f'<option value="agent:{coder.id}">Code Agent</option>' in html
        assert f'<option value="person:{person.id}">' in html
        assert f'<option value="agent:{sdr.id}">' not in html
        assert "Their Agent" not in html

    def test_assignees_show_working_and_error_on_the_avatar_and_hide_stopped(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        statuses = {
            "Work Agent": AgentStatus.WORKING,
            "Broken Agent": AgentStatus.ERROR,
            "Done Agent": AgentStatus.STOPPED,
            "Idle Agent": AgentStatus.NONE,
        }
        work_agent_id = 0
        for name, status in statuses.items():
            agent = AgentFactory.create(workspace_id=workspace_id, name=name)
            work_agent_id = agent.id if name == "Work Agent" else work_agent_id
            assign_task.execute(
                workspace_id, task_id, Actor.agent(agent.id), actor=Actor.agent(agent.id)
            )
            if status is not AgentStatus.NONE:
                set_agent_status.execute(Actor.agent(agent.id), task_id, status)
        client.force_login(person)

        html = modal(client, task_id)

        rows = {name: _assignee_row(html, name) for name in statuses}
        work, broken = rows["Work Agent"], rows["Broken Agent"]
        assert '<span class="avatar-signal st-working" aria-hidden="true"></span>' in work
        since = localtime(status_changed_at(task_id, work_agent_id)).strftime("%H:%M")
        last = localtime(newest_entry_at(task_id)).strftime("%H:%M")
        assert (
            f'<span class="block text-[11px] text-text-2">Working since {since} · '
            f"last activity {last}</span>"
        ) in work
        assert '<span class="avatar-signal st-error" aria-hidden="true">!</span>' in broken
        assert '<span class="block text-[11px] font-semibold text-err">Error</span>' in broken
        for quiet in ("Done Agent", "Idle Agent"):
            assert "avatar-signal" not in rows[quiet]
            assert "stopped" not in rows[quiet]
            assert "text-[11px]" not in rows[quiet]
        # The timeline is history: it still says the agent stopped.
        assert "Done Agent is now stopped" in _timeline_html(html)

    def test_another_workspace_task_is_404(self, client: Client, person: User) -> None:
        column = ColumnFactory.create()
        theirs = create_task.execute(
            column.board.workspace_id, column.id, TaskData(title="X"), actor=a_person()
        )
        client.force_login(person)

        assert client.get(f"/t/{theirs.id}/").status_code == 404
        assert client.get(f"/t/{theirs.id}/", headers=HTMX).status_code == 404
        assert (
            client.post(f"/t/{theirs.id}/assignees/", {"assignee": "person:1"}).status_code == 404
        )

    def test_without_htmx_redirects_to_the_board_with_the_modal_open(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.get(f"/t/{task_id}/")

        assert response.status_code == 302
        assert response["Location"] == f"{card_page(task_id)}"

    def test_knows_its_own_url_and_the_board_url_to_go_back_to(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        assert f'data-url="{card_page(task_id)}"' in html
        assert f'data-board-url="{board_page(board_id)}"' in html
        assert re.search(rf'<a href="{board_page(board_id)}"[^>]*aria-label="Close"', html)

    def test_has_the_comments_and_activity_section(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        assert re.search(r"<h3[^>]*>Comments &amp; activity</h3>", html)
        assert re.search(r"<h3[^>]*>Description</h3>", html)
        assert 'id="task-timeline"' in html

    def test_the_card_title_opens_the_modal(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        link = re.search(rf'<a href="/t/{task_id}/"[^>]*>', html)
        assert link, "card link not found"
        assert f'hx-get="/t/{task_id}/"' in link.group(0)
        assert 'hx-target="#task-modal-slot"' in link.group(0)
        assert f'data-task-link="{task_id}"' in link.group(0)
        assert '<div id="task-modal-slot">' in html
        assert "tasks/modal.js" in html

    def test_the_whole_card_is_the_title_link(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        # K63: the title link stretches over the card (.card-link::after in
        # core/static/css/app.css) and [data-card] lifts the inner controls.
        # Still one link per card: no extra tab stop.
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        card = re.search(rf'<article [^>]*data-task="{task_id}".*?</article>', html, re.S)
        assert card, "card not found"
        article = re.match(r"<article [^>]*>", card.group(0))
        assert article
        assert "data-card" in article.group(0)
        assert re.search(r'class="[^"]*\brelative\b', article.group(0))
        links = re.findall(r"<a [^>]*data-task-link[^>]*>", card.group(0))
        assert len(links) == 1
        assert re.search(r'class="[^"]*\bcard-link\b', links[0])


@pytest.mark.integration
@pytest.mark.django_db
class TestCloseBar:
    """K296: a sticky bar on top of the modal keeps Close in reach while scrolling."""

    def test_the_bar_opens_the_dialog_with_the_key_the_short_title_and_close(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        bar = re.search(
            r'<dialog [^>]*>\s*<div class="task-modal-bar"[^>]*>(.*?)</div>', html, re.S
        )
        assert bar, "the bar is not the dialog's first child"
        assert re.search(
            r'<span id="task-modal-key" class="task-modal-bar-key">S\d+</span>', bar.group(1)
        )
        assert re.search(
            r'<span id="task-modal-bar-title" class="task-modal-bar-title" aria-hidden="true">Call</span>',
            bar.group(1),
        )
        assert re.search(
            r'<a href="/b/\d+-[a-z0-9-]+/" data-close aria-label="Close" class="task-modal-x">\u00d7</a>',
            bar.group(1),
        )

    def test_size_toggle_then_close_are_the_first_tab_stops_and_close_is_the_only_close(
        self, client: Client, person: User, task_id: int
    ) -> None:
        """K296: the bar's controls come first. K388: the Maximize/Restore
        toggle sits left of Close, so it is the first Tab stop and Close the
        second; the Tab order follows the visual order."""
        client.force_login(person)

        html = modal(client, task_id)

        first_controls = re.search(
            r"<dialog [^>]*>.*?(<(?:a href|button)[^>]*>).*?(<(?:a href|button)[^>]*>)", html, re.S
        )
        assert first_controls
        assert "data-size-toggle" in first_controls.group(1)
        assert 'aria-label="Close"' in first_controls.group(2)
        assert html.count("data-close") == 1

    def test_the_title_sits_in_a_head_no_swap_replaces(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        assert re.search(r'<div data-modal-head>.*?<div id="task-title-field"', html, re.S)

    def test_saving_the_title_updates_the_bar_out_of_band(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/edit/", {"title": "Call Acme"}, headers=HTMX)

        assert response.status_code == 200
        assert (
            '<span id="task-modal-bar-title" hx-swap-oob="innerHTML">Call Acme</span>'
            in response.content.decode()
        )

    def test_a_refused_title_leaves_the_bar_alone(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/edit/", {"title": "  "}, headers=HTMX)

        assert response.status_code == 422
        assert "task-modal-bar-title" not in response.content.decode()

    def test_the_modal_itself_carries_no_out_of_band_bar(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        assert 'id="task-modal-bar-title" hx-swap-oob' not in html


@pytest.mark.integration
@pytest.mark.django_db
class TestAssign:
    def test_assigns_a_person_and_returns_the_updated_block(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/assignees/", {"assignee": f"person:{person.id}"}, headers=HTMX
        )

        assert response.status_code == 200
        assert assignees_of(person, task_id) == [Actor.person(person.id)]
        html = response.content.decode()
        assert 'id="assignees"' in html
        assert f'value="person:{person.id}"' in html
        assert "<html" not in html

    @pytest.mark.parametrize("raw", ["agent:²", "person:٣", "person:0"])
    def test_an_id_that_is_not_ascii_digits_is_a_bad_request(
        self, client: Client, person: User, task_id: int, raw: str
    ) -> None:
        # K192: "²".isdigit() is True and int("²") raised, a 500.
        client.force_login(person)
        client.raise_request_exception = False

        response = client.post(f"/t/{task_id}/assignees/", {"assignee": raw}, headers=HTMX)

        assert response.status_code == 400
        assert assignees_of(person, task_id) == []

    def test_the_signed_in_person_is_who_unassigned(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        client.post(f"/t/{task_id}/assignees/", {"assignee": f"person:{person.id}"}, headers=HTMX)

        client.post(
            f"/t/{task_id}/assignees/remove/", {"assignee": f"person:{person.id}"}, headers=HTMX
        )

        assert [entry[:2] for entry in timeline(task_id)][-2:] == [
            ("assigned", Actor.person(person.id)),
            ("unassigned", Actor.person(person.id)),
        ]

    def test_assigning_an_agent_dispatches_task_assigned_to_it(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        sdr = AgentFactory.create(workspace_id=workspace_id, webhook_url="https://sdr.example/h")
        client.force_login(person)

        client.post(f"/t/{task_id}/assignees/", {"assignee": f"agent:{sdr.id}"}, headers=HTMX)
        client.post(f"/t/{task_id}/assignees/", {"assignee": f"agent:{sdr.id}"}, headers=HTMX)

        deliveries = list_deliveries.execute(sdr.id)
        assert [(d.event, d.task_id) for d in deliveries] == [("task.assigned", task_id)]

    def test_idempotent_assigning_twice_keeps_one_assignee(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        for _ in range(2):
            client.post(
                f"/t/{task_id}/assignees/", {"assignee": f"person:{person.id}"}, headers=HTMX
            )

        assert assignees_of(person, task_id) == [Actor.person(person.id)]

    def test_rejects_an_agent_of_another_workspace(
        self, client: Client, person: User, task_id: int
    ) -> None:
        theirs = AgentFactory.create()
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/assignees/", {"assignee": f"agent:{theirs.id}"}, headers=HTMX
        )

        assert response.status_code == 422
        assert b"Only people and agents of this workspace can be assigned." in response.content
        assert assignees_of(person, task_id) == []

    def test_rejects_a_person_who_does_not_open_the_private_board(self, client: Client) -> None:
        # K395.3: assign_task refuses them; the panel shows why, not a 500.
        owner = MembershipFactory.create(role=Role.OWNER).user
        workspace = owner.membership.workspace
        board = BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE)
        task = TaskFactory.create(column__board=board)
        outsider = MembershipFactory.create(workspace=workspace).user
        client.force_login(owner)

        response = client.post(
            f"/t/{task.id}/assignees/", {"assignee": f"person:{outsider.id}"}, headers=HTMX
        )

        assert response.status_code == 422
        assert f"Person {outsider.id} has no access to this board.".encode() in response.content
        assert assignees_of(owner, task.id) == []

    def test_rejects_an_agent_of_another_board(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        # K57.3: the picker no longer offers it; a forged post is refused.
        ops = create_board.execute(person.membership.workspace_id, BoardData(name="Ops"))
        scanner = AgentFactory.create(board_id=ops.id, workspace_id=ops.workspace_id)
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/assignees/", {"assignee": f"agent:{scanner.id}"}, headers=HTMX
        )

        assert response.status_code == 422
        assert (
            f"agent_id {scanner.id} belongs to board &quot;Ops&quot;, not to this task&#x27;s "
            f"board &quot;Sales&quot; (list_agents with board_id={board_id})."
        ) in response.content.decode()
        assert assignees_of(person, task_id) == []

    @pytest.mark.parametrize("value", ["", "robot:1", "agent:x", "person"])
    def test_rejects_a_malformed_choice(
        self, client: Client, person: User, task_id: int, value: str
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/assignees/", {"assignee": value}, headers=HTMX)

        assert response.status_code == 400
        assert assignees_of(person, task_id) == []

    def test_without_htmx_goes_back_to_the_panel(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/assignees/", {"assignee": f"person:{person.id}"})

        assert response.status_code == 302
        assert response["Location"] == f"/t/{task_id}/"

    def test_without_htmx_an_error_is_flashed_on_the_panel(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/assignees/",
            {"assignee": f"agent:{AgentFactory.create().id}"},
            follow=True,
        )

        assert response.redirect_chain == [
            (f"/t/{task_id}/", 302),
            (f"{card_page(task_id)}", 302),
        ]
        dialog = _dialog(response.content.decode())
        assert "Only people and agents of this workspace can be assigned." in dialog

    def test_unassigning_an_agent_drops_it_and_its_status(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        sdr = AgentFactory.create(workspace_id=workspace_id)
        assign_task.execute(workspace_id, task_id, Actor.agent(sdr.id), actor=Actor.agent(sdr.id))
        set_agent_status.execute(Actor.agent(sdr.id), task_id, AgentStatus.ERROR)
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/assignees/remove/", {"assignee": f"agent:{sdr.id}"}, headers=HTMX
        )

        assert response.status_code == 200
        assert assignees_of(person, task_id) == []
        assert f'<option value="agent:{sdr.id}">' in response.content.decode()


def board_layout(person: User, board_id: int) -> list[tuple[int, int | None, str]]:
    tasks = list_tasks.execute(person.membership.workspace_id, board_id)
    return [(t.column_id, t.position, t.title) for t in tasks]


@pytest.fixture
def three_tasks(person: User, board_id: int) -> tuple[int, int, list[int]]:
    """Three tasks in To do; returns (todo id, doing id, task ids)."""
    workspace_id = person.membership.workspace_id
    todo, doing, _ = list_columns.execute(workspace_id, board_id)
    ids = [
        create_task.execute(workspace_id, todo.id, TaskData(title=t), actor=a_person()).id
        for t in "ABC"
    ]
    return todo.id, doing.id, ids


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveTask:
    def test_drag_moves_the_card_and_keeps_positions_contiguous(
        self, client: Client, person: User, board_id: int, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        todo, doing, (_, b, _) = three_tasks
        client.force_login(person)

        response = client.post(f"/t/{b}/move/", {"column_id": doing, "position": 0}, headers=HTMX)

        assert response.status_code == 204
        assert board_layout(person, board_id) == [(todo, 0, "A"), (todo, 1, "C"), (doing, 0, "B")]

    def test_dragging_into_a_trigger_column_dispatches_to_assigned_agents(
        self, client: Client, person: User, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        workspace_id = person.membership.workspace_id
        _, doing, (a, _, _) = three_tasks
        set_column_trigger.execute(workspace_id, doing, is_trigger=True)
        sdr = AgentFactory.create(workspace_id=workspace_id, webhook_url="https://sdr.example/h")
        assign_task.execute(workspace_id, a, Actor.agent(sdr.id), actor=Actor.agent(sdr.id))
        client.force_login(person)

        for _ in range(2):
            client.post(f"/t/{a}/move/", {"column_id": doing, "position": 0}, headers=HTMX)

        deliveries = list_deliveries.execute(sdr.id)
        assert [(d.event, d.task_id) for d in deliveries] == [("task.entered_trigger_column", a)]

    def test_replay_of_the_same_move_lands_in_the_same_place(
        self, client: Client, person: User, board_id: int, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        todo, _, (a, _, _) = three_tasks
        client.force_login(person)

        for _ in range(2):
            client.post(f"/t/{a}/move/", {"column_id": todo, "position": 2}, headers=HTMX)

        assert board_layout(person, board_id) == [(todo, 0, "B"), (todo, 1, "C"), (todo, 2, "A")]

    def test_without_position_and_without_js_goes_to_the_bottom_and_back_to_the_panel(
        self, client: Client, person: User, board_id: int, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        todo, _, (a, _, _) = three_tasks
        client.force_login(person)

        response = client.post(f"/t/{a}/move/", {"column_id": todo})

        assert response.status_code == 302
        assert response["Location"] == f"/t/{a}/"
        assert board_layout(person, board_id)[-1] == (todo, 2, "A")

    def test_a_column_of_another_board_is_rejected(
        self, client: Client, person: User, board_id: int, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        _, _, (a, _, _) = three_tasks
        workspace_id = person.membership.workspace_id
        other = create_board.execute(workspace_id, BoardData(name="Other"))
        foreign_column = list_columns.execute(workspace_id, other.id)[0].id
        before = board_layout(person, board_id)
        client.force_login(person)

        response = client.post(f"/t/{a}/move/", {"column_id": foreign_column}, headers=HTMX)

        assert response.status_code == 422
        assert response["Content-Type"].startswith("text/plain")
        assert response.content.decode() == "Column not found."
        assert board_layout(person, board_id) == before

    def test_another_workspace_task_is_404(self, client: Client, person: User) -> None:
        column = ColumnFactory.create()
        theirs = create_task.execute(
            column.board.workspace_id, column.id, TaskData(title="X"), actor=a_person()
        )
        client.force_login(person)

        response = client.post(f"/t/{theirs.id}/move/", {"column_id": column.id}, headers=HTMX)

        assert response.status_code == 404

    @pytest.mark.parametrize("data", [{}, {"column_id": "x"}, {"column_id": 1, "position": -1}])
    def test_rejects_malformed_input(
        self, client: Client, person: User, three_tasks: tuple[int, int, list[int]], data: dict
    ) -> None:
        _, _, (a, _, _) = three_tasks
        client.force_login(person)

        response = client.post(f"/t/{a}/move/", data, headers=HTMX)

        assert response.status_code == 400
        assert response["Content-Type"].startswith("text/plain")
        assert response.content.decode() == "Give a column and a position of 0 or more."

    def test_panel_offers_the_board_columns_with_the_current_one_selected(
        self, client: Client, person: User, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        todo, doing, (a, _, _) = three_tasks
        client.force_login(person)

        html = modal(client, a)

        assert f'action="/t/{a}/column/"' in html
        assert f'<option value="{todo}" selected>To do</option>' in html
        assert f'<option value="{doing}">Doing</option>' in html

    def test_board_makes_cards_draggable(
        self, client: Client, person: User, board_id: int, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        todo, _, (a, _, _) = three_tasks
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        assert "sortablejs@1.15.6" in html
        assert "/static/tasks/drag.js" in html
        assert f'data-column-id="{todo}"' in html
        assert f'data-move-url="/t/{a}/move/"' in html
        assert 'aria-live="polite"' in html

    def test_board_has_a_visible_alert_for_a_refused_move(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        alert = re.search(r'<p id="board-move-error"[^>]*>', html)
        assert alert, "no move error region on the board"
        tag = alert.group(0)
        assert 'role="alert"' in tag
        assert " hidden" in tag
        assert "bg-err-soft" in tag
        assert "text-err" in tag


def _ask(person: User, task_id: int, question: str, event_id: str) -> int:
    workspace_id = person.membership.workspace_id
    sdr = AgentFactory.create(
        workspace_id=workspace_id, name=f"SDR {event_id}", webhook_url="https://sdr.example/h"
    )
    asked = request_approval.execute(
        Actor.agent(sdr.id), workspace_id, task_id, question, "Send", event_id
    )
    return asked.pk


def _ask_options(person: User, task_id: int, options: list[str], *, multiple: bool = False) -> int:
    """K269: an agent's request offering `options` (the first recommended)."""
    workspace_id = person.membership.workspace_id
    sdr = AgentFactory.create(workspace_id=workspace_id, name="SDR")
    return request_approval.execute(
        Actor.agent(sdr.id),
        workspace_id,
        task_id,
        "Which one?",
        "Go with A",
        "e-options",
        options=options,
        multiple=multiple,
    ).pk


def _approved(person: User, request_id: int) -> tuple[str, tuple[str, ...], str]:
    asked = get_approval_request.execute(person.membership.workspace_id, request_id)
    return asked.state, asked.choices, asked.answer


def _wait_boxes(html: str) -> list[str]:
    return re.findall(r"<section [^>]*data-waitbox.*?</section>", html, re.S)


class _InheritedHx(HTMLParser):
    """The hx-* attributes the first link of a fragment inherits.

    htmx resolves hx-swap, hx-disabled-elt etc. up the DOM: an attribute on
    an enclosing element applies to the link unless the link sets its own.
    """

    VOID = frozenset({"input", "br", "img", "meta", "link", "hr"})

    def __init__(self) -> None:
        super().__init__()
        self.open: list[dict[str, str | None]] = []
        self.inherited: dict[str, str | None] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        own = dict(attrs)
        if tag == "a" and self.inherited is None:
            self.inherited = {
                name: value
                for ancestor in self.open
                for name, value in ancestor.items()
                if name.startswith("hx-") and name not in own
            }
        if tag not in self.VOID:
            self.open.append(own)

    def handle_endtag(self, tag: str) -> None:
        if tag not in self.VOID:
            self.open.pop()


def _first_link_inherits(fragment: str) -> dict[str, str | None] | None:
    parser = _InheritedHx()
    parser.feed(fragment)
    return parser.inherited


def _dialog(html: str) -> str:
    """The task modal of a full page (the board behind it has cards too),
    not the skeleton in its <template> (K89.1)."""
    page = re.sub(r'<template id="task-modal-skeleton">.*?</template>', "", html, flags=re.S)
    [dialog] = re.findall(r"<dialog [^>]*id=\"task-modal\".*?</dialog>", page, re.S)
    return dialog


@pytest.mark.integration
@pytest.mark.django_db
class TestWaitBox:
    def test_board_card_shows_the_open_question(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        _ask(person, task_id, "Draft ready. OK to send?", "e1")
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        [box] = _wait_boxes(html)
        assert "Waiting on you" in box
        assert "Draft ready. OK to send?" in box
        assert f'href="/t/{task_id}/"' in box and ">Details<" in box

    def test_card_details_link_inherits_nothing_from_the_answer_form(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        # K59: inside the answer form, "Details" inherited its
        # hx-disabled-elt="find button" (a link holds no button: htmx threw on
        # null and never sent the request) and its hx-swap="outerHTML" (which
        # would replace #task-modal-slot itself).
        _ask(person, task_id, "Draft ready. OK to send?", "e1")
        client.force_login(person)

        [box] = _wait_boxes(client.get(board_page(board_id)).content.decode())

        details = re.search(r"<a [^>]*>Details</a>", box)
        assert details, "Details link not found"
        assert f'hx-get="/t/{task_id}/"' in details.group(0)
        assert 'hx-target="#task-modal-slot"' in details.group(0)
        assert _first_link_inherits(box) == {}

    def test_after_a_supersede_card_and_panel_show_only_the_new_question(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        _ask(person, task_id, "Old question?", "e1")
        _ask(person, task_id, "New question?", "e2")
        client.force_login(person)

        board = client.get(board_page(board_id)).content.decode()
        panel = modal(client, task_id)

        for html in (board, panel):
            [box] = _wait_boxes(html)
            assert "New question?" in box
        assert "Old question?" not in board
        # The panel's timeline keeps the old one, struck through (#19).
        old = re.search(r'<li [^>]*data-kind="approval_requested".*?</li>', panel, re.S)
        assert old is not None
        assert "Old question?" in old.group(0)
        assert "tl-bubble-superseded" in old.group(0)
        assert "Old question?" not in panel.replace(old.group(0), "")

    def test_panel_shows_the_question_and_who_asked(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        [box] = _wait_boxes(modal(client, task_id))

        assert "Waiting on you · SDR e1" in box
        assert "Send it?" in box

    def test_waiting_card_ring_derives_from_the_wait_border_token(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        # The ring must follow --wait-border, not a copy of its RGB value, so a
        # token change (or a future theme) cannot leave the ring behind.
        _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        card = re.search(rf'<article class="([^"]*)" data-task="{task_id}"', html)
        assert card, "waiting card not found"
        ring = "shadow-[0_0_0_3px_color-mix(in_srgb,var(--wait-border)_25%,transparent)]"
        assert ring in card.group(1).split()
        assert "rgba(" not in card.group(1)

    def test_no_open_request_no_wait_box(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)

        assert _wait_boxes(client.get(board_page(board_id)).content.decode()) == []
        assert _wait_boxes(modal(client, task_id)) == []


def _state(person: User, request_id: int) -> tuple[str, str]:
    asked = get_approval_request.execute(person.membership.workspace_id, request_id)
    return asked.state, asked.answer


@pytest.mark.integration
@pytest.mark.django_db
class TestAnswerApproval:
    def test_card_offers_the_action_on_the_open_request(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        _ask(person, task_id, "Old?", "e1")
        request_id = _ask(person, task_id, "New?", "e2")
        client.force_login(person)

        [box] = _wait_boxes(client.get(board_page(board_id)).content.decode())

        assert f'hx-post="/approvals/{request_id}/answer/"' in box
        assert 'name="action" value="approve"' in box and ">Send</button>" in box

    def test_panel_offers_a_reply_box_and_both_actions(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        [box] = _wait_boxes(modal(client, task_id))

        assert f'action="/approvals/{request_id}/answer/"' in box
        assert re.search(r'<label for="(answer-text)"[^>]*>Your reply \(optional\)</label>', box)
        assert '<textarea id="answer-text" name="text"' in box
        assert 'value="approve"' in box and 'value="reply"' in box

    def test_the_reply_keeps_its_draft_per_request_and_the_card_can_say_draft(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        # K359.3: js/drafts.js keys the reply by its request, drops drafts of
        # another request ([data-wait-request]) and shows the card's chip.
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        [box] = _wait_boxes(modal(client, task_id))
        board = client.get(board_page(board_id)).content.decode()

        assert f'data-wait-request="{request_id}"' in box
        assert re.search(
            rf'<textarea id="answer-text" name="text" rows="2" data-draft="answer:{request_id}" '
            rf'data-draft-task="{task_id}"',
            box,
        )
        assert 'id="answer-draft-hint" data-draft-hint hidden' in box
        [card_box] = _wait_boxes(board)
        assert f'data-wait-request="{request_id}"' in card_box
        assert re.search(r'<p class="mt-1.5" data-draft-chip hidden>.*?Draft</span></p>', board)

    def test_approving_from_the_card_swaps_in_the_card_without_its_wait_box(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/", {"action": "approve"}, headers=HTMX
        )

        html = response.content.decode()
        assert response.status_code == 200
        assert f'data-task="{task_id}"' in html and _wait_boxes(html) == []
        assert _state(person, request_id) == ("approved", "")

    def test_approving_a_request_with_options_chooses_the_recommended_one(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K269.1: until the modal offers the options (K269.2), the card's
        # one button approves the first, recommended option.
        workspace_id = person.membership.workspace_id
        sdr = AgentFactory.create(workspace_id=workspace_id)
        request_id = request_approval.execute(
            Actor.agent(sdr.id), workspace_id, task_id, "Which?", None, "e1", options=["X", "Y"]
        ).pk
        client.force_login(person)

        client.post(f"/approvals/{request_id}/answer/", {"action": "approve"}, headers=HTMX)

        asked = get_approval_request.execute(workspace_id, request_id)
        assert (asked.state, asked.choices) == ("approved", ("A",))

    def test_idempotent_double_click_records_one_answer(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)
        url = f"/approvals/{request_id}/answer/"

        first = client.post(url, {"action": "approve", "text": "one"}, headers=HTMX)
        second = client.post(url, {"action": "approve", "text": "two"}, headers=HTMX)

        assert (first.status_code, second.status_code) == (200, 200)
        assert _state(person, request_id) == ("approved", "one")

    def test_answering_wakes_the_asking_agent_once_even_on_a_double_click(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        sdr_id = get_approval_request.execute(person.membership.workspace_id, request_id).agent_id
        client.force_login(person)
        url = f"/approvals/{request_id}/answer/"

        client.post(url, {"action": "reply", "text": "Not yet"}, headers=HTMX)
        client.post(url, {"action": "reply", "text": "Not yet"}, headers=HTMX)

        deliveries = list_deliveries.execute(sdr_id)
        assert [(d.event, d.task_id) for d in deliveries] == [("approval.answered", task_id)]

    def test_a_stale_card_gets_the_new_question_and_an_error(
        self, client: Client, person: User, task_id: int
    ) -> None:
        old = _ask(person, task_id, "Old?", "e1")
        new = _ask(person, task_id, "New?", "e2")
        client.force_login(person)

        response = client.post(f"/approvals/{old}/answer/", {"action": "approve"}, headers=HTMX)

        html = response.content.decode()
        assert response.status_code == 422
        assert "This request was superseded" in html
        [box] = _wait_boxes(html)
        assert "New?" in box and f"/approvals/{new}/answer/" in box
        assert (_state(person, old), _state(person, new)) == (("superseded", ""), ("open", ""))

    def test_a_card_whose_agent_was_archived_gets_an_error_not_a_500(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K109 review: archiving the asking agent withdraws its request.
        request_id = _ask(person, task_id, "Send it?", "e1")
        agent_id = get_approval_request.execute(person.membership.workspace_id, request_id).agent_id
        archive_agent.execute(person.membership.workspace_id, agent_id, actor=a_person())
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/", {"action": "approve"}, headers=HTMX
        )

        html = response.content.decode()
        assert response.status_code == 422
        assert "This request was withdrawn: the agent that asked was archived." in html
        assert f'data-task="{task_id}"' in html and _wait_boxes(html) == []
        assert _state(person, request_id) == ("withdrawn", "")

    def test_a_panel_whose_agent_was_archived_flashes_the_error(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        agent_id = get_approval_request.execute(person.membership.workspace_id, request_id).agent_id
        archive_agent.execute(person.membership.workspace_id, agent_id, actor=a_person())
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/", {"action": "reply", "text": "Ok"}, follow=True
        )

        assert response.status_code == 200
        dialog = _dialog(response.content.decode())
        assert "This request was withdrawn: the agent that asked was archived." in dialog
        assert _wait_boxes(dialog) == []
        assert _state(person, request_id) == ("withdrawn", "")

    def test_replying_from_the_panel_without_js_goes_back_to_it(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "reply", "text": "Wait for Monday."},
            follow=True,
        )

        assert response.redirect_chain == [
            (f"/t/{task_id}/", 302),
            (f"{card_page(task_id)}", 302),
        ]
        html = response.content.decode()
        assert "Reply sent." in _dialog(html) and _wait_boxes(html) == []
        assert _state(person, request_id) == ("replied", "Wait for Monday.")

    def test_a_blank_reply_is_flashed_and_changes_nothing(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/", {"action": "reply", "text": " "}, follow=True
        )

        assert "A reply needs some text." in response.content.decode()
        assert _state(person, request_id) == ("open", "")

    def test_a_stale_panel_flashes_and_shows_the_new_question(
        self, client: Client, person: User, task_id: int
    ) -> None:
        old = _ask(person, task_id, "Old?", "e1")
        _ask(person, task_id, "New?", "e2")
        client.force_login(person)

        response = client.post(f"/approvals/{old}/answer/", {"action": "approve"}, follow=True)

        dialog = _dialog(response.content.decode())
        assert "This request was superseded" in dialog
        [box] = _wait_boxes(dialog)
        assert "New?" in box
        assert _state(person, old) == ("superseded", "")

    def test_the_modal_answers_in_place(self, client: Client, person: User, task_id: int) -> None:
        # K164: the modal's Approve posts with htmx into its wait slot: the
        # slot comes back empty, the timeline, the live region and the
        # top-bar counter out of band; no reload.
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/", {"action": "approve"}, headers=IN_MODAL
        )

        html = response.content.decode()
        assert response.status_code == 200
        assert _wait_boxes(html) == []
        assert '<span id="task-modal-status" hx-swap-oob="innerHTML">Approved.</span>' in html
        assert 'id="task-timeline" hx-swap-oob="true"' in html
        assert "approved" in _timeline_html(html)
        assert 'id="waiting-pill" hx-swap-oob="true"' in html
        assert "<dialog" not in html
        assert _state(person, request_id) == ("approved", "")

    def test_the_modal_answer_counts_this_board_apart(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        # K161 + K164: after an answer in the modal, the top-bar pill is the
        # one of the task's board: amber for its own requests, a gray +N
        # for the other boards.
        workspace_id = person.membership.workspace_id
        request_id = _ask(person, task_id, "Send it?", "e1")
        other = create_task.execute(
            workspace_id, todo_id(person, board_id), TaskData(title="Other"), actor=a_person()
        ).id
        _ask(person, other, "Still open?", "e2")
        ops = create_board.execute(workspace_id, BoardData(name="Ops"))
        elsewhere = create_task.execute(
            workspace_id, todo_id(person, ops.id), TaskData(title="Deck"), actor=a_person()
        ).id
        ops_agent = Actor.agent(AgentFactory.create(board_id=ops.id).id)
        request_approval.execute(ops_agent, workspace_id, elsewhere, "Share it?", None, "e3")
        client.force_login(person)

        html = client.post(
            f"/approvals/{request_id}/answer/", {"action": "approve"}, headers=IN_MODAL
        ).content.decode()

        pill = re.search(r'<span id="waiting-pill"[^>]*>', html)
        assert pill is not None
        assert 'data-here="1" data-elsewhere="1"' in pill[0] and "bg-wait-soft" in pill[0]
        assert re.search(r"<b [^>]*data-waiting-here>1</b>", html)
        assert re.search(r"<b [^>]*data-waiting-elsewhere>\+1</b>", html)

    def test_a_reply_in_the_modal_lands_in_the_timeline(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        html = client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "reply", "text": "Wait for v3"},
            headers=IN_MODAL,
        ).content.decode()

        assert ">Reply sent.</span>" in html
        assert "Wait for v3" in _timeline_html(html)
        assert _state(person, request_id) == ("replied", "Wait for v3")

    def test_a_stale_modal_answer_shows_the_new_question_and_why(
        self, client: Client, person: User, task_id: int
    ) -> None:
        old = _ask(person, task_id, "Old?", "e1")
        _ask(person, task_id, "New?", "e2")
        client.force_login(person)

        response = client.post(f"/approvals/{old}/answer/", {"action": "approve"}, headers=IN_MODAL)

        html = response.content.decode()
        assert response.status_code == 422
        assert "This request was superseded" in html
        [box] = _wait_boxes(html)
        assert "New?" in box

    def test_the_modal_form_posts_in_place_with_a_sending_state(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        [box] = _wait_boxes(modal(client, task_id))

        form = re.search(r"<form .*?</form>", box, re.S)
        assert form is not None
        tag = form[0][: form[0].index(">") + 1]
        assert 'hx-target="#task-wait-slot"' in tag and 'hx-swap="innerHTML"' in tag
        assert 'data-send="Sending…"' in tag and 'hx-sync="this:drop"' in tag
        assert re.search(r'value="approve"[^>]*data-send-verb="Approving…"', form[0])
        assert re.search(r'value="reply"[^>]*data-send-verb="Sending…"', form[0])

    def test_another_workspace_request_is_404(self, client: Client, person: User) -> None:
        column = ColumnFactory.create()
        workspace_id = column.board.workspace_id
        theirs = create_task.execute(workspace_id, column.id, TaskData(title="X"), actor=a_person())
        sdr = Actor.agent(AgentFactory.create(workspace_id=workspace_id).id)
        asked = request_approval.execute(sdr, workspace_id, theirs.id, "Go?", None, "e1")
        client.force_login(person)

        response = client.post(f"/approvals/{asked.pk}/answer/", {"action": "approve"})

        assert response.status_code == 404

    def test_rejects_an_unknown_action(self, client: Client, person: User, task_id: int) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        response = client.post(f"/approvals/{request_id}/answer/", {"action": "reject"})

        assert response.status_code == 400
        assert _state(person, request_id) == ("open", "")


@pytest.mark.integration
@pytest.mark.django_db
class TestApprovalOptions:
    """K269.2 (option A, approval 264): the card keeps one button, the
    modal chooses among the options, through the same answer_approval use
    case as the MCP approve tool."""

    def test_a_single_choice_card_approves_the_recommended_option(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        request_id = _ask_options(person, task_id, ["Ship", "Wait", "Drop"])
        client.force_login(person)

        [box] = _wait_boxes(client.get(board_page(board_id)).content.decode())

        assert "3 options · A recommended" in box
        assert '<input type="hidden" name="choices" value="A">' in box
        assert 'name="action" value="approve"' in box and ">Go with A</button>" in box
        assert f'hx-get="/t/{task_id}/"' in box and ">Details</a>" in box
        assert f'hx-post="/approvals/{request_id}/answer/"' in box

    def test_a_multiple_choice_card_opens_the_modal_to_choose(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        _ask_options(person, task_id, ["PR URL", "Select", "Text"], multiple=True)
        client.force_login(person)

        [box] = _wait_boxes(client.get(board_page(board_id)).content.decode())

        assert "3 options · pick in Details" in box
        assert re.search(rf'<a href="/t/{task_id}/" hx-get="/t/{task_id}/"[^>]*>Choose…</a>', box)
        assert 'value="approve"' not in box and ">Details</a>" not in box

    def test_the_modal_offers_radios_with_the_recommended_one_checked(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _ask_options(person, task_id, ["Ship", "Wait"])
        client.force_login(person)

        [box] = _wait_boxes(modal(client, task_id))

        assert "<legend" in box and "Choose one</legend>" in box
        assert re.search(r'<input type="radio" name="choices" value="A"[^>]* checked', box)
        assert re.search(r'<input type="radio" name="choices" value="B"(?![^>]* checked)', box)
        assert box.count("Recommended") == 1 and "Ship" in box and "Wait" in box
        assert '<input type="hidden" name="choose" value="1">' in box
        assert re.search(r'<label for="answer-text"[^>]*>Note \(optional\)</label>', box)
        assert ">Send A</button>" in box and ">Reply instead</button>" in box

    def test_the_modal_offers_checkboxes_for_several(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _ask_options(person, task_id, ["Ship", "Wait"], multiple=True)
        client.force_login(person)

        [box] = _wait_boxes(modal(client, task_id))

        assert "Choose one or more</legend>" in box
        assert re.search(r'<input type="checkbox" name="choices" value="A"[^>]* checked', box)
        assert re.search(r'<input type="checkbox" name="choices" value="B"(?![^>]* checked)', box)
        assert ">Send 1 choice</button>" in box

    def test_choosing_in_the_modal_approves_with_the_choice_and_the_note(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask_options(person, task_id, ["Ship", "Wait", "Drop"])
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "approve", "choose": "1", "choices": ["B"], "text": "Monday."},
            headers=IN_MODAL,
        )

        assert response.status_code == 200
        assert _approved(person, request_id) == ("approved", ("B",), "Monday.")
        timeline_html = _timeline_html(response.content.decode())
        assert "chose" in timeline_html
        assert re.search(r"<b[^>]*>B</b>\s*Wait", timeline_html)

    def test_choosing_several_approves_with_all_of_them(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask_options(person, task_id, ["Ship", "Wait", "Drop"], multiple=True)
        client.force_login(person)

        client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "approve", "choose": "1", "choices": ["C", "A"]},
            headers=IN_MODAL,
        )

        assert _approved(person, request_id) == ("approved", ("A", "C"), "")

    def test_choosing_none_of_several_is_refused_in_place(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # Without a choice the use case would take the recommended one; in
        # the modal the person unchecked it, so nothing is sent.
        request_id = _ask_options(person, task_id, ["Ship", "Wait"], multiple=True)
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "approve", "choose": "1"},
            headers=IN_MODAL,
        )

        html = response.content.decode()
        assert response.status_code == 422
        assert '<p role="alert"' in html and "Choose at least one option." in html
        assert len(_wait_boxes(html)) == 1
        assert _approved(person, request_id) == ("open", (), "")

    def test_two_choices_on_a_single_choice_request_are_refused(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask_options(person, task_id, ["Ship", "Wait"])
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "approve", "choose": "1", "choices": ["A", "B"]},
            headers=IN_MODAL,
        )

        assert response.status_code == 422
        assert "Choose exactly one option." in response.content.decode()
        assert _approved(person, request_id) == ("open", (), "")

    def test_reply_instead_sends_the_text_and_no_choice(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask_options(person, task_id, ["Ship", "Wait"])
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "reply", "choose": "1", "choices": ["B"], "text": "Neither."},
            headers=IN_MODAL,
        )

        assert response.status_code == 200
        assert _approved(person, request_id) == ("replied", (), "Neither.")

    def test_the_card_button_approves_the_recommended_option(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask_options(person, task_id, ["Ship", "Wait"])
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "approve", "choices": ["A"]},
            headers=HTMX,
        )

        assert response.status_code == 200 and _wait_boxes(response.content.decode()) == []
        assert _approved(person, request_id) == ("approved", ("A",), "")

    def test_without_js_a_choice_goes_back_to_the_task(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask_options(person, task_id, ["Ship", "Wait"])
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "approve", "choose": "1", "choices": ["B"]},
            follow=True,
        )

        assert "Approved." in _dialog(response.content.decode())
        assert _approved(person, request_id) == ("approved", ("B",), "")

    def test_a_request_without_options_offers_no_choice(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        [card] = _wait_boxes(client.get(board_page(board_id)).content.decode())
        [box] = _wait_boxes(modal(client, task_id))

        for html in (card, box):
            assert 'name="choices"' not in html and 'name="choose"' not in html
            assert "options ·" not in html and "Recommended" not in html
        assert "Your reply (optional)" in box and ">Reply</button>" in box

    def test_the_modal_timeline_shows_the_choice(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask_options(person, task_id, ["Ship", "Wait", "Drop"], multiple=True)
        answer_approval.execute(
            Actor.person(person.pk),
            person.membership.workspace_id,
            request_id,
            True,
            None,
            ["A", "C"],
        )
        client.force_login(person)

        timeline_html = _timeline_html(modal(client, task_id))

        assert re.search(r"<b[^>]*>A</b>\s*Ship", timeline_html)
        assert re.search(r"<b[^>]*>C</b>\s*Drop", timeline_html)
        assert not re.search(r"<b[^>]*>B</b>\s*Wait", timeline_html)


@pytest.mark.integration
@pytest.mark.django_db
class TestWaitingCounterUpdates:
    def test_the_board_poll_carries_the_current_count(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        response = client.get(f"/b/{board_id}/live/")

        assert response.status_code == 200
        assert re.search(r"<b [^>]*data-waiting-here>1</b>", response.content.decode())

    def test_the_poll_swaps_only_the_inner_parts_so_focus_survives(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        # The <summary> is what holds keyboard focus. The board's poll (K38)
        # must leave it (and its <details>) in place and swap only what is
        # inside it.
        _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        html = client.get(f"/b/{board_id}/live/").content.decode()

        assert _counter_parts(html) == ["waiting-pill", "waiting-list"]
        assert 'id="waiting"' not in html
        assert "Send it?" in html

    def test_approving_from_the_card_swaps_only_the_counter_inner_parts(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        html = client.post(
            f"/approvals/{request_id}/answer/", {"action": "approve"}, headers=HTMX
        ).content.decode()

        assert _counter_parts(html) == ["waiting-pill", "waiting-list"]
        assert "<details" not in html and "<summary" not in html
        # K180: the last answer hides the counter (app.css, data-waiting-none).
        assert re.search(r'<span id="waiting-pill" hx-swap-oob="true"[^>]* data-waiting-none', html)


def _counter_parts(html: str) -> list[str]:
    return re.findall(r'<\w+ id="(waiting-[a-z]+)" hx-swap-oob="true"', html)


def _stored(person: User, task_id: int) -> tuple[str, str, int]:
    task = get_task.execute(person.membership.workspace_id, task_id)
    return task.title, task.description, task.column_id


def _without_csrf(content: bytes) -> str:
    """The page, with the per-response CSRF token blanked out."""
    return re.sub(r'name="csrfmiddlewaretoken" value="[^"]*"', "", content.decode())


def _status(html: str) -> str:
    """The text swapped into the modal's live region (out of band)."""
    found = re.search(r'<span id="task-modal-status" hx-swap-oob="innerHTML">(.*?)</span>', html)
    assert found, "no status update"
    return found.group(1)


@pytest.mark.integration
@pytest.mark.django_db
class TestInlineEdit:
    def test_the_modal_offers_to_edit_the_title_and_description(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        assert re.search(
            r'<h2 id="task-modal-title"[^>]*><button type="button"[^>]*data-edit', html
        )
        title_form = re.search(r'<form [^>]*data-inline-edit="title"[^>]*>', html)
        assert title_form and f'hx-post="/t/{task_id}/edit/"' in title_form.group(0)
        assert " hidden" in title_form.group(0)
        assert re.search(r'<label for="task-title-input"[^>]*>Task title</label>', html)
        assert re.search(r'<textarea id="task-description-input" name="description"', html)
        assert ">Add a more detailed description…<" in html
        assert 'id="task-modal-status"' in html and 'role="status"' in html

    def test_the_description_keeps_its_draft_in_this_browser(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K359.2: js/drafts.js keys the draft by data-draft and data-draft-task,
        # says it in [data-draft-notice] (read mode) and [data-draft-hint].
        client.force_login(person)

        html = modal(client, task_id)

        assert re.search(
            r'<textarea id="task-description-input"[^>]*data-draft="description" '
            rf'data-draft-task="{task_id}"',
            html,
        )
        assert re.search(r'<div data-draft-notice role="status" hidden', html)
        assert 'id="task-description-draft-hint" data-draft-hint hidden' in html
        assert (
            "Markdown · <span data-send-keys>Ctrl+Enter</span> to save · Esc cancels and discards"
            " the draft" in html
        )

    def test_saves_the_title_and_answers_with_it_in_read_mode(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/edit/", {"title": " Call  Acme "}, headers=HTMX)

        assert response.status_code == 200
        html = response.content.decode()
        assert re.search(
            r'<h2 id="task-modal-title"[^>]*><button[^>]*>Call Acme</button>',
            html,
        )
        assert _status(html) == "Title saved."
        assert _stored(person, task_id)[:2] == ("Call Acme", "")

    def test_saves_the_description_keeping_its_line_breaks(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/edit/", {"description": "Line 1\n\nLine 2\n"}, headers=HTMX
        )

        assert response.status_code == 200
        assert _description_body(response.content.decode()) == "<p>Line 1</p>\n<p>Line 2</p>\n"
        assert _status(response.content.decode()) == "Description saved."
        assert _stored(person, task_id)[:2] == ("Call", "Line 1\n\nLine 2")

    def test_idempotent_saving_twice_ends_in_the_same_state(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        first = client.post(f"/t/{task_id}/edit/", {"title": "Call Acme"}, headers=HTMX)
        second = client.post(f"/t/{task_id}/edit/", {"title": "Call Acme"}, headers=HTMX)

        assert (first.status_code, second.status_code) == (200, 200)
        assert _without_csrf(first.content) == _without_csrf(second.content)
        assert _stored(person, task_id)[:2] == ("Call Acme", "")

    def test_a_blank_title_comes_back_in_edit_mode_with_the_error(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/edit/", {"title": "  "}, headers=HTMX)

        assert response.status_code == 422
        html = response.content.decode()
        form = re.search(r'<form [^>]*data-inline-edit="title"[^>]*>', html)
        assert form and " hidden" not in form.group(0)
        assert re.search(r'<input id="task-title-input"[^>]*aria-invalid="true"', html)
        assert 'aria-describedby="task-title-error"' in html
        assert re.search(
            r'id="task-title-error"[^>]*role="alert"[^>]*>Task title is required\.', html
        )
        assert _stored(person, task_id)[0] == "Call"

    def test_without_htmx_goes_back_to_the_modal_with_a_flash(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/edit/", {"title": ""}, follow=True)

        assert response.redirect_chain[-1] == (f"{card_page(task_id)}", 302)
        assert "Task title is required." in _dialog(response.content.decode())

    def test_without_htmx_a_save_goes_back_to_the_modal(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/edit/", {"description": "Notes"})

        assert (response.status_code, response["Location"]) == (302, f"/t/{task_id}/")
        assert _stored(person, task_id)[:2] == ("Call", "Notes")

    def test_nothing_to_save_is_a_bad_request(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        assert client.post(f"/t/{task_id}/edit/", {}, headers=HTMX).status_code == 400

    def test_another_workspace_task_is_404(self, client: Client, person: User) -> None:
        column = ColumnFactory.create()
        theirs = create_task.execute(
            column.board.workspace_id, column.id, TaskData(title="X"), actor=a_person()
        )
        client.force_login(person)

        response = client.post(f"/t/{theirs.id}/edit/", {"title": "Mine"}, headers=HTMX)

        assert response.status_code == 404
        assert get_task.execute(column.board.workspace_id, theirs.id).title == "X"


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveFromTheModal:
    def test_the_modal_column_opens_the_move_to_select(
        self, client: Client, person: User, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        _, _, (a, _, _) = three_tasks
        client.force_login(person)

        html = modal(client, a)

        assert re.search(r'<button type="button"[^>]*data-focus="move-column"[^>]*>', html)
        move = re.search(r'<form [^>]*id="move-to"[^>]*>', html)
        assert move and f'hx-post="/t/{a}/column/"' in move.group(0)
        assert f'action="/t/{a}/column/"' in move.group(0)

    def test_moves_to_the_bottom_and_answers_with_the_new_column(
        self, client: Client, person: User, board_id: int, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        _, doing, (a, _, _) = three_tasks
        client.force_login(person)

        response = client.post(f"/t/{a}/column/", {"column_id": doing}, headers=HTMX)

        assert response.status_code == 200
        html = response.content.decode()
        assert f'<option value="{doing}" selected>Doing</option>' in html
        assert re.search(r'<span id="task-column-name" hx-swap-oob="true"[^>]*>Doing</span>', html)
        assert _status(html) == "Moved to Doing."
        assert _stored(person, a)[2] == doing

    def test_idempotent_moving_twice_lands_in_the_same_place(
        self, client: Client, person: User, board_id: int, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        _, doing, (a, _, _) = three_tasks
        client.force_login(person)

        for _ in range(2):
            client.post(f"/t/{a}/column/", {"column_id": doing}, headers=HTMX)

        assert [(c, p, t) for c, p, t in board_layout(person, board_id) if t == "A"] == [
            (doing, 0, "A")
        ]

    def test_a_column_of_another_board_comes_back_with_the_error(
        self, client: Client, person: User, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        todo, _, (a, _, _) = three_tasks
        foreign = ColumnFactory.create().id
        client.force_login(person)

        response = client.post(f"/t/{a}/column/", {"column_id": foreign}, headers=HTMX)

        assert response.status_code == 422
        assert re.search(r'role="alert"[^>]*>Column not found\.', response.content.decode())
        assert _stored(person, a)[2] == todo

    def test_without_htmx_goes_back_to_the_modal(
        self, client: Client, person: User, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        _, doing, (a, _, _) = three_tasks
        client.force_login(person)

        response = client.post(f"/t/{a}/column/", {"column_id": doing})

        assert response.status_code == 302
        assert response["Location"] == f"/t/{a}/"
        assert _stored(person, a)[2] == doing

    def test_without_htmx_a_refused_column_is_flashed_in_the_modal(
        self, client: Client, person: User, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        todo, _, (a, _, _) = three_tasks
        client.force_login(person)

        response = client.post(
            f"/t/{a}/column/", {"column_id": ColumnFactory.create().id}, follow=True
        )

        assert "Column not found." in _dialog(response.content.decode())
        assert _stored(person, a)[2] == todo

    def test_a_missing_column_is_a_bad_request(
        self, client: Client, person: User, three_tasks: tuple[int, int, list[int]]
    ) -> None:
        _, _, (a, _, _) = three_tasks
        client.force_login(person)

        assert client.post(f"/t/{a}/column/", {}, headers=HTMX).status_code == 400

    def test_another_workspace_task_is_404(self, client: Client, person: User) -> None:
        column = ColumnFactory.create()
        theirs = create_task.execute(
            column.board.workspace_id, column.id, TaskData(title="X"), actor=a_person()
        )
        client.force_login(person)

        response = client.post(f"/t/{theirs.id}/column/", {"column_id": column.id}, headers=HTMX)

        assert response.status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestNoWebhookSection:
    def test_the_modal_shows_no_webhook_even_after_a_delivery(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K64: webhooks are hidden from the app; the agent was still called
        # (the backend keeps them until K72 decides).
        workspace_id = person.membership.workspace_id
        sdr = AgentFactory.create(
            workspace_id=workspace_id, name="SDR Agent", webhook_url="https://sdr.example/h"
        )
        assign_task.execute(workspace_id, task_id, Actor.agent(sdr.id), actor=a_person())
        client.force_login(person)

        html = modal(client, task_id)

        assert [d.event for d in list_deliveries.execute(sdr.id)] == ["task.assigned"]
        assert "SDR Agent" in html
        assert "data-webhook" not in html
        assert "webhook" not in html.lower()
        assert "Queued" not in html


def _timeline_html(html: str) -> str:
    match = re.search(r'<ol id="task-timeline".*?</ol>', html, flags=re.DOTALL)
    assert match is not None, "no timeline in the page"
    return match.group(0)


def _items(html: str) -> list[tuple[str, str]]:
    """(data-kind, data-look) of each timeline item, top to bottom."""
    return re.findall(r'<li [^>]*data-kind="([a-z_]+)" data-look="(event|bubble)"', html)


@pytest.mark.integration
@pytest.mark.django_db
class TestTimeline:
    def test_events_are_lines_dialogue_is_bubbles_oldest_first(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        me = Actor.person(person.id)
        sdr = AgentFactory.create(workspace_id=workspace_id, name="SDR Agent", color="green")
        doing = list_columns.execute(workspace_id, board_id)[1].id
        move_task.execute(workspace_id, task_id, doing, actor=me)
        add_comment.execute(workspace_id, task_id, "Draft is up:\n- v2", actor=Actor.agent(sdr.id))
        request = request_approval.execute(
            Actor.agent(sdr.id), workspace_id, task_id, "Send it?", "Send", "e-1"
        )
        answer_approval.execute(me, workspace_id, request.pk, False, "Shorter, please")
        client.force_login(person)

        timeline = _timeline_html(modal(client, task_id))

        assert _items(timeline) == [
            ("created", "event"),
            ("moved", "event"),
            ("comment", "bubble"),
            ("approval_requested", "bubble"),
            ("replied", "bubble"),
        ]
        assert "moved this from To do to Doing" in timeline
        assert "<p>Draft is up:</p>\n<ul>\n<li>v2</li>\n</ul>" in timeline
        assert "--c: var(--agent-green)" in timeline
        assert ">Agent</span>" in timeline
        assert ">Answered</span>" in timeline
        assert '<p class="tl-quote-lead">SDR Agent asked:</p><div class="md"><p>Send it?</p>' in (
            timeline
        )
        assert "<p>Shorter, please</p>" in timeline
        assert "Shorter, please" in timeline
        assert re.search(r'<time datetime="[0-9T:.+-]+" title="[^"]+">just now</time>', timeline)

    def test_an_integration_is_named_and_tagged_never_as_an_agent(
        self, client: Client, person: User, board_id: int
    ) -> None:
        # K134.2: its name as the author, a neutral "Integration" tag, a square
        # neutral avatar; no agent color, no "Agent" tag.
        workspace_id = person.membership.workspace_id
        inbox = list_columns.execute(workspace_id, board_id)[0]
        integration = IntegrationFactory.create(
            column_id=inbox.id, board_id=board_id, name="Sentry"
        )
        sentry = Actor.integration(integration.pk)
        task = create_task.execute(workspace_id, inbox.id, TaskData(title="Crash"), actor=sentry)
        add_comment.execute(workspace_id, task.id, "New occurrence", actor=sentry)
        client.force_login(person)

        timeline = _timeline_html(modal(client, task.id))

        created, comment = timeline.split('<li class="tl-item')[1:]
        assert "Sentry created this task in To do" in created
        assert '<span class="tl-tag tl-tag-muted">Integration</span>' in created
        assert '<span class="tl-avatar tl-avatar-integration" aria-hidden="true">S</span>' in (
            comment
        )
        assert '<b class="font-semibold text-text">Sentry</b>' in comment
        assert '<span class="tl-tag tl-tag-muted">Integration</span>' in comment
        assert "--agent-" not in timeline
        assert ">Agent</span>" not in timeline

    def test_a_task_without_activity_says_so(self, client: Client, person: User) -> None:
        workspace = person.membership.workspace
        task = TaskFactory.create(column__board__workspace=workspace)
        client.force_login(person)

        timeline = _timeline_html(modal(client, task.id))

        assert _items(timeline) == []
        assert "No activity yet." in timeline

    def test_shows_the_newest_200(self, client: Client, person: User, task_id: int) -> None:
        workspace_id = person.membership.workspace_id
        for number in range(200):
            add_comment.execute(
                workspace_id, task_id, f"Note {number}", actor=Actor.person(person.id)
            )
        client.force_login(person)

        items = _items(_timeline_html(modal(client, task_id)))

        assert (len(items), items[0][0]) == (200, "comment")

    def test_the_deep_link_shows_it_too(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)

        html = client.get(card_page(task_id)).content.decode()

        assert _items(_timeline_html(html)) == [("created", "event")]

    def test_renaming_in_the_modal_refreshes_it(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/edit/", {"title": "Call Acme"}, headers=HTMX)

        html = response.content.decode()
        assert '<ol id="task-timeline" hx-swap-oob="true"' in html
        assert "renamed this to “Call Acme”" in _timeline_html(html)

    def test_moving_in_the_modal_refreshes_it(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        done = list_columns.execute(person.membership.workspace_id, board_id)[2].id
        client.force_login(person)

        response = client.post(f"/t/{task_id}/column/", {"column_id": done}, headers=HTMX)

        assert "moved this from To do to Done" in _timeline_html(response.content.decode())

    def test_assigning_in_the_modal_refreshes_it(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/assignees/", {"assignee": f"person:{person.id}"}, headers=HTMX
        )

        assert "took this task" in _timeline_html(response.content.decode())


def _comment_form(html: str) -> str:
    match = re.search(r'<form id="comment-form".*?</form>', html, flags=re.DOTALL)
    assert match is not None, "no comment form"
    return match.group(0)


@pytest.mark.integration
@pytest.mark.django_db
class TestCommentBox:
    def test_the_modal_has_a_labelled_box_under_the_timeline(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        form = _comment_form(html)
        assert html.index('id="task-timeline"') < html.index('id="comment-form"')
        assert f'hx-post="/t/{task_id}/comments/"' in form
        assert re.search(r'<label for="comment-text"[^>]*>Write a comment or update</label>', form)
        assert "<span data-send-keys>Ctrl+Enter</span> to post · line breaks are kept" in form
        assert "data-send-shortcut" in form

    def test_the_box_keeps_its_draft_per_card_in_this_browser(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K359.1: js/drafts.js keys the draft by data-draft and data-draft-task,
        # and fills [data-draft-hint]; the person comes from base.html.
        client.force_login(person)

        html = modal(client, task_id)

        form = _comment_form(html)
        assert f'data-draft="comment" data-draft-task="{task_id}"' in form
        assert re.search(r'<span id="comment-draft-hint" data-draft-hint hidden', form)
        page = client.get(f"/t/{task_id}/", follow=True).content.decode()
        assert f'src="/static/js/drafts.js" data-person="{person.pk}"' in page

    def test_posts_as_the_signed_in_person_and_refreshes_the_timeline(
        self, client: Client, person: User, task_id: int
    ) -> None:
        person.first_name, person.last_name = "Ana", "Lima"
        person.save()
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/comments/", {"text": " Looks good.\nShip it \n"}, headers=HTMX
        )

        assert response.status_code == 200
        html = response.content.decode()
        timeline = _timeline_html(html)
        assert _items(timeline)[-1] == ("comment", "bubble")
        assert '<b class="font-semibold text-text">Ana Lima</b>' in timeline
        assert "<p>Looks good.<br>\nShip it</p>" in timeline
        assert '<span id="task-modal-status" hx-swap-oob="innerHTML">Comment posted.</span>' in html
        assert re.search(r'<textarea id="comment-text"[^>]*></textarea>', _comment_form(html))
        entry = list_activity.execute(person.membership.workspace_id, task_id)[-1]
        assert (entry.kind, entry.author.id, entry.text) == (
            "comment",
            person.id,
            "Looks good.\nShip it",
        )

    def test_the_fresh_box_after_a_post_keeps_the_avatar(
        self, client: Client, person: User, task_id: int
    ) -> None:
        person.first_name, person.last_name = "Ana", "Lima"
        person.save()
        client.force_login(person)

        response = client.post(f"/t/{task_id}/comments/", {"text": "Hi"}, headers=HTMX)

        form = _comment_form(response.content.decode())
        # K219.4: the one avatar partial, a gray circle without a photo.
        assert 'rounded-full bg-border text-text-2" aria-hidden="true">AL</span>' in form

    def test_only_the_box_after_a_post_asks_to_show_the_new_comment(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        posted = client.post(f"/t/{task_id}/comments/", {"text": "Hi"}, headers=HTMX)
        rejected = client.post(f"/t/{task_id}/comments/", {"text": " "}, headers=HTMX)

        assert re.search(r"<form [^>]*\bdata-posted\b", _comment_form(posted.content.decode()))
        assert "data-posted" not in _comment_form(rejected.content.decode())
        assert "data-posted" not in _comment_form(modal(client, task_id))

    def test_rejects_an_empty_comment_and_keeps_what_was_typed(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/comments/", {"text": "  \n "}, headers=HTMX)

        assert response.status_code == 422
        form = _comment_form(response.content.decode())
        assert 'aria-invalid="true"' in form
        assert 'aria-describedby="comment-error comment-draft-hint comment-keys"' in form
        assert re.search(r'<p id="comment-error"[^>]*>A comment needs some text\.</p>', form)
        kinds = [e.kind for e in list_activity.execute(person.membership.workspace_id, task_id)]
        assert kinds == ["created"]

    def test_takes_15000_characters_and_refuses_15001_keeping_the_text(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K430: three times the old 5000.
        client.force_login(person)

        posted = client.post(f"/t/{task_id}/comments/", {"text": "x" * 15000}, headers=HTMX)
        refused = client.post(f"/t/{task_id}/comments/", {"text": "y" * 15001}, headers=HTMX)

        assert (posted.status_code, refused.status_code) == (200, 422)
        form = _comment_form(refused.content.decode())
        assert re.search(
            r'<p id="comment-error"[^>]*>A comment must be at most 15000 characters\.</p>', form
        )
        assert "y" * 15001 in form
        entries = list_activity.execute(person.membership.workspace_id, task_id)
        assert [e.text for e in entries if e.kind == "comment"] == ["x" * 15000]

    def test_rejects_a_nul_and_gives_back_the_text_without_it(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/comments/", {"text": "Ship\x00 it"}, headers=HTMX)

        assert response.status_code == 422
        html = response.content.decode()
        form = _comment_form(html)
        assert 'aria-invalid="true"' in form
        assert re.search(
            r'<p id="comment-error"[^>]*>A comment cannot contain a NUL character\.</p>', form
        )
        assert re.search(r'<textarea id="comment-text"[^>]*>Ship it</textarea>', form)
        assert "Comment posted." not in html and "task-timeline" not in html
        kinds = [e.kind for e in list_activity.execute(person.membership.workspace_id, task_id)]
        assert kinds == ["created"]

    def test_comments_by_a_person_and_an_agent_show_their_authors(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        coder = AgentFactory.create(workspace_id=workspace_id, name="Code Agent", color="blue")
        add_comment.execute(workspace_id, task_id, "On it", actor=Actor.agent(coder.id))
        client.force_login(person)

        response = client.post(f"/t/{task_id}/comments/", {"text": "Thanks"}, headers=HTMX)

        bubbles = re.findall(
            r'<li [^>]*data-kind="comment".*?<b [^>]*>([^<]+)</b>.*?<div class="tl-text md"><p>([^<]+)</p>',
            _timeline_html(response.content.decode()),
            flags=re.DOTALL,
        )
        assert bubbles == [("Code Agent", "On it"), (person.username, "Thanks")]

    def test_without_js_goes_back_to_the_modal(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        posted = client.post(f"/t/{task_id}/comments/", {"text": "Hi"})
        empty = client.post(f"/t/{task_id}/comments/", {"text": ""}, follow=True)

        assert posted.status_code == 302
        assert posted["Location"] == f"/t/{task_id}/"
        assert "A comment needs some text." in empty.content.decode()

    def test_without_js_a_nul_goes_back_to_the_modal_with_the_error(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/comments/", {"text": "a\x00b"}, follow=True)

        assert response.redirect_chain[0] == (f"/t/{task_id}/", 302)
        assert "A comment cannot contain a NUL character." in response.content.decode()
        kinds = [e.kind for e in list_activity.execute(person.membership.workspace_id, task_id)]
        assert kinds == ["created"]

    def test_a_task_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        other = TaskFactory.create()
        client.force_login(person)

        response = client.post(f"/t/{other.id}/comments/", {"text": "Hi"}, headers=HTMX)

        assert response.status_code == 404
        assert list_activity.execute(other.column.board.workspace_id, other.id) == []


def _new_task(person: User, board_id: int, title: str = "Call Acme") -> int:
    return create_task.execute(
        person.membership.workspace_id,
        todo_id(person, board_id),
        TaskData(title=title),
        actor=Actor.person(person.id),
    ).id


def _column_sections(html: str) -> list[str]:
    """Each column's <section> of the board, left to right (not the setup
    banner's, K320, nor any other section of the page)."""
    parts = [part.split("</section>")[0] for part in html.split("<section ")[1:]]
    return [part for part in parts if "data-column=" in part.split(">")[0]]


def _archived_link(html: str) -> str:
    """The board's link to its archived tasks, from <a to </a>."""
    start = html.rindex("<a ", 0, html.index("data-archived-link"))
    return html[start : html.index("</a>", start) + 4]


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveFromTheModal:
    def test_the_modal_of_a_task_on_the_board_offers_archive(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task_id = _new_task(person, board_id)
        client.force_login(person)

        html = client.get(f"/t/{task_id}/", headers=HTMX).content.decode()

        assert f'action="/t/{task_id}/archive/"' in html
        assert "This task is archived" not in html
        assert 'id="move-to"' in html

    def test_archiving_with_htmx_swaps_the_control_and_says_so(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task_id = _new_task(person, board_id)
        client.force_login(person)

        response = client.post(f"/t/{task_id}/archive/", headers=HTMX)

        assert response.status_code == 200
        html = response.content.decode()
        assert html.lstrip().startswith('<div id="task-archive"')
        assert "This task is archived." in html
        assert f'action="/t/{task_id}/unarchive/"' in html
        assert '<span id="task-modal-status" hx-swap-oob="innerHTML">Task archived.</span>' in html
        # "Move to" is replaced by a hint, and the timeline gets the entry.
        assert 'id="move-to-slot" hx-swap-oob="true"' in html
        assert "Restore the task to move it." in html
        assert "archived this task" in html
        assert get_task.execute(person.membership.workspace_id, task_id).archived is True
        assert titles(person, board_id) == []

    def test_without_js_archiving_goes_back_to_the_board(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task_id = _new_task(person, board_id)
        client.force_login(person)

        response = client.post(f"/t/{task_id}/archive/", follow=True)

        assert response.redirect_chain == [(f"{board_page(board_id)}", 302)]
        html = response.content.decode()
        assert "Archived “Call Acme”." in html
        assert f'data-task="{task_id}"' not in html

    def test_restoring_with_htmx_puts_it_back_on_the_board(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task_id = _new_task(person, board_id)
        client.force_login(person)
        client.post(f"/t/{task_id}/archive/")

        html = client.post(f"/t/{task_id}/unarchive/", headers=HTMX).content.decode()

        assert f'action="/t/{task_id}/archive/"' in html
        assert "Task restored to To do." in html
        assert titles(person, board_id) == ["Call Acme"]

    def test_the_deep_link_of_an_archived_task_says_it_is_archived(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task_id = _new_task(person, board_id)
        client.force_login(person)
        client.post(f"/t/{task_id}/archive/")

        html = client.get(card_page(task_id)).content.decode()

        assert "This task is archived." in html
        assert 'id="move-to"' not in html

    @pytest.mark.parametrize("action", ["archive", "unarchive"])
    def test_a_task_of_another_workspace_is_404(
        self, client: Client, person: User, board_id: int, action: str
    ) -> None:
        stranger = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        theirs = create_board.execute(stranger.membership.workspace_id, BoardData(name="X")).id
        task_id = _new_task(stranger, theirs)
        client.force_login(person)

        assert client.post(f"/t/{task_id}/{action}/").status_code == 404


def _parent_with_subtask(person: User, board_id: int) -> tuple[int, int]:
    parent_id = _new_task(person, board_id, "K54")
    child_id = _new_task(person, board_id, "K54.1")
    set_task_parent.execute(
        person.membership.workspace_id, child_id, parent_id, actor=Actor.person(person.id)
    )
    return parent_id, child_id


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveAParent:
    def test_archive_asks_to_confirm_how_many_subtasks_go_and_are_not_done(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent_id, _ = _parent_with_subtask(person, board_id)
        client.force_login(person)

        html = client.get(f"/t/{parent_id}/", headers=HTMX).content.decode()

        assert 'hx-confirm="Archive this task and its 1 subtask? It is not done."' in html

    def test_a_task_without_subtasks_archives_without_confirming(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task_id = _new_task(person, board_id)
        client.force_login(person)

        html = client.get(f"/t/{task_id}/", headers=HTMX).content.decode()

        assert "hx-confirm" not in html

    def test_archiving_and_restoring_a_parent_say_how_many_subtasks_went_along(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent_id, child_id = _parent_with_subtask(person, board_id)
        client.force_login(person)

        archived = client.post(f"/t/{parent_id}/archive/", headers=HTMX).content.decode()
        archived_child = get_task.execute(person.membership.workspace_id, child_id).archived
        restored = client.post(f"/t/{parent_id}/unarchive/", headers=HTMX).content.decode()

        assert (
            '<span id="task-modal-status" hx-swap-oob="innerHTML">Task archived with 1 subtask.</span>'
            in archived
        )
        assert archived_child is True
        assert ">Task restored to To do with 1 subtask.</span>" in restored
        assert get_task.execute(person.membership.workspace_id, child_id).archived is False


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedList:
    def test_the_board_links_to_its_archived_tasks_with_their_count(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task_id = _new_task(person, board_id)
        _new_task(person, board_id, "Kept")
        client.force_login(person)
        client.post(f"/t/{task_id}/archive/")

        html = client.get(board_page(board_id)).content.decode()

        link = _archived_link(html)
        assert link.startswith(
            f'<a href="/b/{board_id}/archived/" data-archived-link aria-label="Archived, 1 task"'
        )
        assert '<b class="font-bold text-text">1</b>' in link
        assert f'data-task="{task_id}"' not in html

    def test_two_archived_tasks_read_as_plural(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)
        for title in ("One", "Two"):
            client.post(f"/t/{_new_task(person, board_id, title)}/archive/")

        link = _archived_link(client.get(board_page(board_id)).content.decode())

        assert 'aria-label="Archived, 2 tasks"' in link
        assert '<b class="font-bold text-text">2</b>' in link

    def test_with_nothing_archived_the_link_stays_without_a_count(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        link = _archived_link(client.get(board_page(board_id)).content.decode())

        assert 'aria-label="Archived, 0 tasks"' in link
        assert "<b" not in link

    def test_the_link_closes_the_last_column_only(
        self, client: Client, person: User, board_id: int
    ) -> None:
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        sections = _column_sections(html)
        assert len(sections) > 1
        assert html.count("data-archived-link") == 1
        assert html.count('data-live-key="archived"') == 1
        assert html.index("data-archived-link") > html.index('id="board-columns"')
        assert ["data-archived-link" in section for section in sections] == [False] * (
            len(sections) - 1
        ) + [True]
        last = sections[-1]
        assert last.index("data-archived-link") > last.index("+ Add task")

    def test_the_link_follows_the_column_that_becomes_last(
        self, client: Client, person: User, board_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        ids = [column.id for column in list_columns.execute(workspace_id, board_id)]
        reorder_columns.execute(workspace_id, board_id, [ids[-1], *ids[:-1]])
        client.force_login(person)

        sections = _column_sections(client.get(board_page(board_id)).content.decode())

        assert f'data-column="{ids[-2]}"' in sections[-1]
        assert "data-archived-link" in sections[-1]
        assert f'data-column="{ids[-1]}"' in sections[0]
        assert "data-archived-link" not in sections[0]

    def test_lists_the_archived_tasks_with_restore(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task_id = _new_task(person, board_id)
        _new_task(person, board_id, "Kept")
        client.force_login(person)
        client.post(f"/t/{task_id}/archive/")

        html = client.get(f"/b/{board_id}/archived/").content.decode()

        assert "1 archived on this board." in html
        assert "Call Acme" in html and "Kept" not in html
        assert "In column To do" in html
        assert f'action="/t/{task_id}/unarchive/"' in html
        assert f'name="next" value="/b/{board_id}/archived/"' in html
        assert 'aria-label="Restore Call Acme"' in html

    def test_restore_from_the_list_comes_back_to_it(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task_id = _new_task(person, board_id)
        client.force_login(person)
        client.post(f"/t/{task_id}/archive/")

        response = client.post(
            f"/t/{task_id}/unarchive/", {"next": f"/b/{board_id}/archived/"}, follow=True
        )

        assert response.redirect_chain == [(f"/b/{board_id}/archived/", 302)]
        html = response.content.decode()
        assert "Restored “Call Acme” to To do." in html
        assert "No archived tasks on this board." in html

    def test_an_outside_next_is_ignored(self, client: Client, person: User, board_id: int) -> None:
        task_id = _new_task(person, board_id)
        client.force_login(person)
        client.post(f"/t/{task_id}/archive/")

        response = client.post(f"/t/{task_id}/unarchive/", {"next": "https://evil.example/"})

        assert response["Location"] == f"{board_page(board_id)}"

    def test_a_board_of_another_workspace_is_404(self, client: Client, person: User) -> None:
        theirs = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Secret")).id
        client.force_login(person)

        assert client.get(f"/b/{theirs}/archived/").status_code == 404


MARKDOWN_COMMENT = (
    "## Status\n"
    "Draft is **ready**, see [the doc](https://docs.example/d).\n"
    "- [x] outline\n"
    "- [ ] review\n\n"
    "```\n<b>raw</b>\n```\n"
    "<script>alert(1)</script>"
)


def _comment_bodies(timeline: str) -> list[str]:
    """The body of each comment bubble, top to bottom."""
    return re.findall(
        r'<li [^>]*data-kind="comment".*?<div class="tl-text md">(.*?)</div>\s*'
        r'(?:<div class="tl-mentioned">|</div>\s*</li>)',
        timeline,
        flags=re.DOTALL,
    )


class _Checklist(HTMLParser):
    """Each `<input>` with the text right after it, attributes as a dict.

    nh3 emits the forced checkbox attributes in a per-process order (its
    attribute map is a hash map), so tests compare dicts, not markup.
    """

    def __init__(self) -> None:
        super().__init__()
        self.items: list[tuple[dict[str, str | None], str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "input":
            self.items.append((dict(attrs), ""))

    def handle_data(self, data: str) -> None:
        if self.items and not self.items[-1][1]:
            self.items[-1] = (self.items[-1][0], data.strip())


def _checklist(body: str) -> list[tuple[dict[str, str | None], str]]:
    parser = _Checklist()
    parser.feed(body)
    return parser.items


@pytest.mark.integration
@pytest.mark.django_db
class TestMarkdownComments:
    def test_the_modal_renders_a_comment_as_sanitized_markdown(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        add_comment.execute(workspace_id, task_id, MARKDOWN_COMMENT, actor=Actor.person(person.id))
        client.force_login(person)

        [body] = _comment_bodies(_timeline_html(modal(client, task_id)))

        assert "<h5>Status</h5>" in body
        assert "<strong>ready</strong>" in body
        assert (
            '<a href="https://docs.example/d" target="_blank" rel="noopener noreferrer">'
            'the doc<span class="sr-only">(opens in new tab)</span></a>'
        ) in body
        assert _checklist(body) == [
            ({"type": "checkbox", "checked": "", "disabled": ""}, "outline"),
            ({"type": "checkbox", "disabled": ""}, "review"),
        ]
        assert "<pre><code>&lt;b&gt;raw&lt;/b&gt;\n</code></pre>" in body
        assert "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>" in body
        assert "<script>" not in body

    def test_posting_refreshes_the_timeline_with_rendered_markdown_and_stores_the_source(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/comments/", {"text": MARKDOWN_COMMENT}, headers=HTMX)

        html = response.content.decode()
        assert '<ol id="task-timeline" hx-swap-oob="true"' in html
        [body] = _comment_bodies(_timeline_html(html))
        assert "<h5>Status</h5>" in body
        assert "<strong>ready</strong>" in body
        entry = list_activity.execute(person.membership.workspace_id, task_id)[-1]
        assert (entry.kind, entry.text) == ("comment", MARKDOWN_COMMENT)

    def test_an_old_plain_comment_keeps_its_line_breaks(
        self, client: Client, person: User, task_id: int
    ) -> None:
        add_comment.execute(
            person.membership.workspace_id,
            task_id,
            "Called them.\nDemo on Friday.",
            actor=Actor.person(person.id),
        )
        client.force_login(person)

        bodies = _comment_bodies(_timeline_html(modal(client, task_id)))

        assert bodies == ["<p>Called them.<br>\nDemo on Friday.</p>\n"]


MARKDOWN_QUESTION = (
    "## Draft\n"
    "Send the **v2** to [Acme](https://acme.example/q)?\n"
    "- [x] proofread\n"
    "- [ ] legal\n\n"
    "[bad](javascript:alert(1)) <script>alert(2)</script>"
)
QUESTION_PREVIEW = (
    "Draft Send the v2 to Acme? proofread legal "
    "[bad](javascript:alert(1)) &lt;script&gt;alert(2)&lt;/script&gt;"
)
SAFE_ACME_LINK = (
    '<a href="https://acme.example/q" target="_blank" rel="noopener noreferrer">'
    'Acme<span class="sr-only">(opens in new tab)</span></a>'
)


def _assert_safe_markdown_question(html: str) -> None:
    """MARKDOWN_QUESTION rendered: structure, safe link, read-only checklist,
    hostile parts left as escaped text."""
    assert "<h5>Draft</h5>" in html
    assert "<strong>v2</strong>" in html
    assert SAFE_ACME_LINK in html
    assert _checklist(html) == [
        ({"type": "checkbox", "checked": "", "disabled": ""}, "proofread"),
        ({"type": "checkbox", "disabled": ""}, "legal"),
    ]
    assert "[bad](javascript:alert(1))" in html and 'href="javascript' not in html
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in html and "<script>" not in html


def _bubble(timeline: str, kind: str) -> str:
    """The one timeline item of `kind`. Split on the items' own opening tag:
    a rendered Markdown list has `</li>`s of its own."""
    found = [
        item
        for item in timeline.split('<li class="tl-item')[1:]
        if f'data-kind="{kind}"' in item.split(">", 1)[0]
    ]
    assert len(found) == 1, f"expected one {kind} item"
    return found[0]


def _md_blocks(html: str, css_class: str) -> list[str]:
    return re.findall(rf'<div class="{css_class}">(.*?)</div>', html, flags=re.DOTALL)


@pytest.mark.integration
@pytest.mark.django_db
class TestMarkdownApprovals:
    """K32.3: what an agent or a person wrote around an approval (question,
    answer, reply) and an agent's own status message render as Markdown;
    our sentences, labels and names stay plain."""

    def _ask(self, person: User, task_id: int, question: str = MARKDOWN_QUESTION) -> int:
        workspace_id = person.membership.workspace_id
        sdr = AgentFactory.create(workspace_id=workspace_id, name="SDR **Agent**")
        return request_approval.execute(
            Actor.agent(sdr.id), workspace_id, task_id, question, "**Send**", "e-md"
        ).pk

    def test_the_timeline_renders_the_question_bubble(
        self, client: Client, person: User, task_id: int
    ) -> None:
        self._ask(person, task_id)
        client.force_login(person)

        bubble = _bubble(_timeline_html(modal(client, task_id)), "approval_requested")

        [body] = _md_blocks(bubble, "tl-text md")
        _assert_safe_markdown_question(body)
        assert '<b class="font-semibold text-text">SDR **Agent**</b>' in bubble
        assert "<span>asked for approval</span>" in bubble

    def test_an_answer_quotes_the_question_with_a_plain_lead(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = self._ask(person, task_id)
        answer_approval.execute(
            Actor.person(person.id),
            person.membership.workspace_id,
            request_id,
            False,
            "Not yet: *legal* first, see [the policy](/b/1/).",
        )
        client.force_login(person)

        bubble = _bubble(_timeline_html(modal(client, task_id)), "replied")

        quote = re.search(r'<blockquote class="tl-quote">(.*?)</blockquote>', bubble, re.S)
        assert quote is not None
        assert '<p class="tl-quote-lead">SDR **Agent** asked:</p>' in quote[1]
        [question] = _md_blocks(quote[1], "md")
        _assert_safe_markdown_question(question)
        [reply] = _md_blocks(bubble.replace(quote[0], ""), "tl-text md")
        assert reply == (
            "<p>Not yet: <em>legal</em> first, see "
            '<a href="/b/1/" target="_blank" rel="noopener noreferrer">'
            'the policy<span class="sr-only">(opens in new tab)</span></a>.</p>\n'
        )

    def test_an_approval_note_renders_too(self, client: Client, person: User, task_id: int) -> None:
        request_id = self._ask(person, task_id, "Ship?")
        answer_approval.execute(
            Actor.person(person.id), person.membership.workspace_id, request_id, True, "Go **now**"
        )
        client.force_login(person)

        bubble = _bubble(_timeline_html(modal(client, task_id)), "approved")

        assert _md_blocks(bubble, "tl-text md") == ["<p>Go <strong>now</strong></p>\n"]
        assert _md_blocks(bubble, "md") == ["<p>Ship?</p>\n"]

    def test_a_superseded_question_keeps_its_struck_through_bubble(
        self, client: Client, person: User, task_id: int
    ) -> None:
        self._ask(person, task_id, "Old **one**?")
        _ask(person, task_id, "New?", "e2")
        client.force_login(person)

        timeline = _timeline_html(modal(client, task_id))

        old = re.search(r'<li [^>]*data-kind="approval_requested".*?</li>', timeline, re.S)
        assert old is not None
        assert 'class="tl-bubble tl-bubble-agent tl-bubble-superseded"' in old[0]
        assert '<div class="tl-text md"><p>Old <strong>one</strong>?</p>' in old[0]

    def test_the_modal_wait_box_renders_the_question_whole(
        self, client: Client, person: User, task_id: int
    ) -> None:
        self._ask(person, task_id)
        client.force_login(person)

        [box] = _wait_boxes(modal(client, task_id))

        [question] = _md_blocks(box, "md")
        _assert_safe_markdown_question(question)
        assert "Waiting on you · SDR **Agent**</p>" in box
        assert ">**Send**</button>" in box

    def test_the_card_wait_box_previews_plain_text_in_its_clamp(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        self._ask(person, task_id)
        client.force_login(person)

        [box] = _wait_boxes(client.get(board_page(board_id)).content.decode())

        preview = re.search(r'<p class="[^"]*line-clamp-4[^"]*"[^>]*>(.*?)</p>', box, re.S)
        assert preview is not None
        assert preview[1] == QUESTION_PREVIEW
        assert 'class="md"' not in box and "<h5>" not in box and '<a href="https' not in box
        assert ">**Send**</button>" in box

    def test_the_waiting_menu_previews_plain_text_in_its_clamp(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        self._ask(person, task_id)
        client.force_login(person)

        html = client.get(f"/b/{board_id}/live/").content.decode()

        preview = re.search(r'<span class="[^"]*line-clamp-2[^"]*">(.*?)</span>', html, re.S)
        assert preview is not None
        assert preview[1] == QUESTION_PREVIEW
        assert "<strong>" not in html and "**" not in preview[1]

    def test_preview_escapes_typed_html(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        self._ask(person, task_id, 'OK <img src=x onerror="alert(1)">?')
        client.force_login(person)

        board = client.get(board_page(board_id)).content.decode()
        menu = client.get(f"/b/{board_id}/live/").content.decode()

        for html in (board, menu):
            assert "OK &lt;img src=x onerror=&quot;alert(1)&quot;&gt;?" in html
            assert "<img" not in html

    def test_answering_from_the_card_counts_that_cards_board_apart(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K161: the counter after an answer is the one of the board the card
        # is on, with the other boards' requests as the gray +N.
        request_id = _ask(person, task_id, "Send it?", "e1")
        ops = create_board.execute(person.membership.workspace_id, BoardData(name="Ops"))
        elsewhere = create_task.execute(
            person.membership.workspace_id,
            todo_id(person, ops.id),
            TaskData(title="Deck"),
            actor=a_person(),
        ).id
        ops_agent = Actor.agent(AgentFactory.create(board_id=ops.id).id)
        request_approval.execute(
            ops_agent, person.membership.workspace_id, elsewhere, "Share it?", None, "e2"
        )
        client.force_login(person)

        html = client.post(
            f"/approvals/{request_id}/answer/", {"action": "approve"}, headers=HTMX
        ).content.decode()

        assert "Nothing waiting on this board, 1 on other boards" in html
        assert re.search(r"<b [^>]*data-waiting-elsewhere>\+1</b>", html)
        assert "data-waiting-here" not in html

    def test_answering_from_the_card_refreshes_the_menu_with_plain_previews(
        self, client: Client, person: User, task_id: int, board_id: int
    ) -> None:
        answered = self._ask(person, task_id)
        other = create_task.execute(
            person.membership.workspace_id,
            todo_id(person, board_id),
            TaskData(title="Other"),
            actor=a_person(),
        ).id
        _ask(person, other, "Still **open**?", "e-other")
        client.force_login(person)

        html = client.post(
            f"/approvals/{answered}/answer/", {"action": "approve"}, headers=HTMX
        ).content.decode()

        menu = re.search(r'<div id="waiting-list" hx-swap-oob="true".*?</div>', html, re.S)
        assert menu is not None
        assert "Still open?" in menu[0] and "<strong>" not in menu[0]
        assert "Draft" not in menu[0]

    def test_replying_in_the_modal_shows_the_rendered_reply(
        self, client: Client, person: User, task_id: int
    ) -> None:
        request_id = self._ask(person, task_id, "Ship?")
        client.force_login(person)

        response = client.post(
            f"/approvals/{request_id}/answer/",
            {"action": "reply", "text": "  Wait for `v3`  "},
            follow=True,
        )

        bubble = _bubble(_timeline_html(response.content.decode()), "replied")
        assert _md_blocks(bubble, "tl-text md") == ["<p>Wait for <code>v3</code></p>\n"]
        assert _state(person, request_id) == ("replied", "Wait for `v3`")

    def test_an_agents_status_message_renders_under_the_plain_sentence(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        coder = AgentFactory.create(workspace_id=workspace_id, name="Code *Agent*")
        assign_task.execute(
            workspace_id, task_id, Actor.agent(coder.id), actor=Actor.agent(coder.id)
        )
        set_agent_status.execute(
            Actor.agent(coder.id),
            task_id,
            AgentStatus.STOPPED,
            "Need the **API key**, see [docs](https://docs.example/k)\n- [ ] key",
        )
        client.force_login(person)

        event = _bubble(_timeline_html(modal(client, task_id)), "status_changed")

        assert 'data-look="event"' in event
        assert "Code *Agent* is now stopped · <time" in event
        [message] = _md_blocks(event, "tl-message md")
        assert "<p>Need the <strong>API key</strong>, see " in message
        assert (
            '<a href="https://docs.example/k" target="_blank" rel="noopener noreferrer">'
            'docs<span class="sr-only">(opens in new tab)</span></a>'
        ) in message
        assert _checklist(message) == [({"type": "checkbox", "disabled": ""}, "key")]

    def test_a_webhook_error_stays_in_the_plain_sentence(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        coder = AgentFactory.create(workspace_id=workspace_id, name="Coder")
        assign_task.execute(
            workspace_id, task_id, Actor.agent(coder.id), actor=Actor.agent(coder.id)
        )
        change_agent_status(
            task_id, coder.id, AgentStatus.ERROR, actor=None, text="HTTP **410** <b>gone</b>"
        )
        client.force_login(person)

        event = _bubble(_timeline_html(modal(client, task_id)), "status_changed")

        assert "Symban set Coder to error: HTTP **410** &lt;b&gt;gone&lt;/b&gt; · <time" in event
        assert 'class="tl-message' not in event and "<strong>" not in event

    def test_generated_sentences_and_titles_stay_plain(
        self, client: Client, person: User, board_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        task = create_task.execute(
            workspace_id,
            todo_id(person, board_id),
            TaskData(title="Call **Acme**"),
            actor=Actor.person(person.id),
        ).id
        client.force_login(person)

        event = _bubble(_timeline_html(modal(client, task)), "created")

        assert "created this task in To do · <time" in event
        board = client.get(board_page(board_id)).content.decode()
        assert ">Call **Acme**</a></h3>" in board

    def test_mcp_writes_and_reads_the_raw_markdown_the_ui_renders(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        sdr = AgentFactory.create(workspace_id=workspace_id, name="SDR")
        assign_task.execute(workspace_id, task_id, Actor.agent(sdr.id), actor=Actor.agent(sdr.id))
        agent = FakeAgent(id=sdr.id, name=sdr.name, workspace_id=workspace_id)
        asked = request_approval_tool.TOOL.handler(
            agent,
            {"task_id": task_id, "question": f"  {MARKDOWN_QUESTION}\n", "event_id": "e-mcp"},
        )
        set_agent_status_tool.TOOL.handler(
            agent, {"task_id": task_id, "status": "stopped", "message": "Need **key**"}
        )

        request_id = asked["approval_request"]["id"]
        read = get_approval_request_tool.TOOL.handler(agent, {"request_id": request_id})
        activity = list_activity_tool.TOOL.handler(agent, {"task_id": task_id})["activity"]

        assert read["approval_request"]["question"] == MARKDOWN_QUESTION
        texts = {entry["kind"]: entry["text"] for entry in activity}
        assert texts["approval_requested"] == MARKDOWN_QUESTION
        assert texts["status_changed"] == "Need **key**"
        client.force_login(person)
        [box] = _wait_boxes(modal(client, task_id))
        [question] = _md_blocks(box, "md")
        _assert_safe_markdown_question(question)


MARKDOWN_DESCRIPTION = (
    "# Goal\n"
    "Close the *Acme* deal, see [the brief](https://docs.example/b).\n"
    "- [x] call\n"
    "- [ ] quote\n\n"
    "1. first\n"
    "2. second\n\n"
    "Run `make <deploy>` first.\n\n"
    '<img src=x onerror="alert(1)"><script>alert(2)</script>'
)

# Sequences that break a naive <textarea> or attribute: an early </textarea>,
# entities that must not be decoded, both quotes, a comment opener, template
# syntax and an indented code block after the first line.
AWKWARD_DESCRIPTION = (
    "Before</textarea><script>alert(1)</script>\n"
    "&amp; &lt;b&gt; \"double\" 'single' <!-- {{ x }} {% y %}\n\n"
    "    indented code\n"
    "</TEXTAREA >end"
)


def _describe(person: User, task_id: int, description: str) -> None:
    update_task.execute(
        person.membership.workspace_id,
        task_id,
        TaskEdit(description=description),
        actor=Actor.person(person.id),
    )


def _description_field(html: str) -> str:
    """The description field as shown: without its <template data-optimistic>
    (K89.3), the inert parts tasks/inline_edit.js shows while a save is out."""
    match = re.search(r'<section id="task-description-field".*?</section>', html, flags=re.DOTALL)
    assert match is not None, "no description field"
    return re.sub(r"<template data-optimistic>.*?</template>", "", match.group(0), flags=re.DOTALL)


def _optimistic_parts(html: str) -> str:
    match = re.search(r"<template data-optimistic>(.*?)</template>", html, flags=re.DOTALL)
    assert match is not None, "no optimistic template"
    return match.group(1)


def _description_body(html: str) -> str:
    """The rendered description: its read container's inner HTML. The only
    <div> sanitized Markdown has is a table's scroll box, closed right after
    its </table> (K199), so the first other </div> closes the container."""
    match = re.search(
        r'<div id="task-description-body" class="md[^"]*"[^>]*>(.*?)(?<!</table>)</div>',
        _description_field(html),
        flags=re.DOTALL,
    )
    assert match is not None, "no rendered description"
    return match.group(1)


class _FieldReader(HTMLParser):
    """What a browser would make of the description field: links that sit
    inside a button, the [data-edit] controls with their text, the raw
    source the textarea holds and the form's data-original."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.button_depth = 0
        self.links_in_buttons = 0
        self.body_in_button = False
        self.edit_controls: list[tuple[dict[str, str | None], str]] = []
        self.original: str | None = None
        self.textarea: str | None = None
        self._in_edit = False
        self._in_textarea = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        if tag == "button":
            self.button_depth += 1
            if "data-edit" in found:
                self.edit_controls.append((found, ""))
                self._in_edit = True
        elif tag == "a" and self.button_depth:
            self.links_in_buttons += 1
        elif tag == "div" and found.get("id") == "task-description-body":
            self.body_in_button = self.button_depth > 0
        elif tag == "form" and found.get("data-inline-edit") == "description":
            self.original = found["data-original"]
        elif tag == "textarea":
            self._in_textarea = True
            self.textarea = ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "button":
            self.button_depth -= 1
            self._in_edit = False
        elif tag == "textarea":
            self._in_textarea = False
            # HTML drops one newline right after <textarea>; html.parser does not.
            if self.textarea and self.textarea.startswith("\n"):
                self.textarea = self.textarea[1:]

    def handle_data(self, data: str) -> None:
        if self._in_textarea:
            self.textarea = (self.textarea or "") + data
        elif self._in_edit:
            attrs, text = self.edit_controls[-1]
            self.edit_controls[-1] = (attrs, text + data)


def _read_field(html: str) -> _FieldReader:
    reader = _FieldReader()
    reader.feed(_description_field(html))
    return reader


@pytest.mark.integration
@pytest.mark.django_db
class TestMarkdownDescription:
    def test_the_modal_renders_the_description_as_sanitized_markdown(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _describe(person, task_id, MARKDOWN_DESCRIPTION)
        client.force_login(person)

        body = _description_body(modal(client, task_id))

        assert "<h4>Goal</h4>" in body
        assert "<em>Acme</em>" in body
        assert (
            '<a href="https://docs.example/b" target="_blank" rel="noopener noreferrer">'
            'the brief<span class="sr-only">(opens in new tab)</span></a>'
        ) in body
        # K34: the description's boxes are the clickable ones
        # (TestDescriptionChecklist); every other text keeps them disabled.
        assert [
            (attrs.get("data-text"), "disabled" in attrs, text) for attrs, text in _checklist(body)
        ] == [
            ("call", False, "call"),
            ("quote", False, "quote"),
        ]
        assert "<ol>\n<li>first</li>\n<li>second</li>\n</ol>" in body
        assert "<code>make &lt;deploy&gt;</code>" in body
        assert "<script" not in body and "<img" not in body
        assert "&lt;script&gt;alert(2)&lt;/script&gt;" in body

    def test_read_mode_is_a_prose_block_with_a_separate_edit_button(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _describe(person, task_id, MARKDOWN_DESCRIPTION)
        client.force_login(person)

        field = _read_field(modal(client, task_id))

        assert not field.body_in_button
        assert field.links_in_buttons == 0
        [(edit, text)] = field.edit_controls
        assert text == "Edit"
        assert edit["aria-label"] == "Edit description"
        assert edit["type"] == "button"
        assert "pre-wrap" not in _description_field(modal(client, task_id)).split("<form")[0]

    def test_an_empty_description_shows_the_prompt_and_still_offers_edit(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        assert 'id="task-description-body"' not in _description_field(html)
        labels = [
            (attrs.get("aria-label"), text) for attrs, text in _read_field(html).edit_controls
        ]
        assert labels == [
            ("Edit description", "Edit"),
            (None, "Add a more detailed description…"),
        ]

    def test_carries_what_an_optimistic_save_shows(
        self, client: Client, person: User, task_id: int
    ) -> None:
        """K89.3: tasks/inline_edit.js shows the typed source as plain text
        (pre-wrap), or the prompt when emptied, until the answer comes."""
        _describe(person, task_id, MARKDOWN_DESCRIPTION)
        client.force_login(person)

        html = modal(client, task_id)

        parts = _optimistic_parts(html)
        assert re.search(
            r'<div class="md whitespace-pre-wrap[^"]*" data-optimistic-text></div>', parts
        )
        assert ">Add a more detailed description…</button>" in parts
        notes = re.findall(r"<p [^>]*data-saving-note[^>]*>Saving…</p>", html)
        assert len(notes) == 2
        assert all('aria-hidden="true"' in note and " hidden" in note for note in notes)

    def test_the_editor_holds_the_raw_source_byte_for_byte(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _describe(person, task_id, AWKWARD_DESCRIPTION)
        client.force_login(person)

        html = modal(client, task_id)

        field = _read_field(html)
        assert field.textarea == AWKWARD_DESCRIPTION
        assert field.original == AWKWARD_DESCRIPTION
        assert "<script>alert(1)" not in html

    def test_a_leading_newline_inside_the_editor_survives_the_html_parser(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        assert re.search(r'<textarea id="task-description-input"[^>]*>\n</textarea>', html)

    def test_saving_with_htmx_answers_rendered_with_status_and_timeline(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/edit/", {"description": f"  {MARKDOWN_DESCRIPTION}\n\n"}, headers=HTMX
        )

        assert response.status_code == 200
        html = response.content.decode()
        assert "<h4>Goal</h4>" in _description_body(html)
        assert _read_field(html).textarea == MARKDOWN_DESCRIPTION
        assert _status(html) == "Description saved."
        assert "edited the description" in _timeline_html(html)
        assert '<ol id="task-timeline" hx-swap-oob="true"' in html
        assert _stored(person, task_id)[1] == MARKDOWN_DESCRIPTION

    def test_saving_without_htmx_goes_back_to_the_modal_rendered(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/edit/", {"description": AWKWARD_DESCRIPTION}, follow=True
        )

        assert response.redirect_chain[-1] == (f"{card_page(task_id)}", 302)
        html = _dialog(response.content.decode())
        assert "<p>Before&lt;/textarea&gt;&lt;script&gt;" in _description_body(html)
        assert _read_field(html).textarea == AWKWARD_DESCRIPTION
        assert _stored(person, task_id)[1] == AWKWARD_DESCRIPTION

    def test_mcp_get_task_still_returns_the_raw_markdown(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        client.post(f"/t/{task_id}/edit/", {"description": MARKDOWN_DESCRIPTION}, headers=HTMX)

        result = get_task_tool.TOOL.handler(
            FakeAgent(workspace_id=person.membership.workspace_id), {"task_id": task_id}
        )

        assert result["task"]["description"] == MARKDOWN_DESCRIPTION


CHECKLIST = "Release:\n\n- [x] Domain\n- [ ] Use *case*\n\n```\n- [ ] not an item\n```"
CONFLICT_ALERT = (
    "The description changed. Someone else edited it, so your change was not "
    "saved. This is the latest version: check the item again."
)


def _toggle(
    client: Client, task_id: int, item: int, text: str, checked: bool
) -> "_MonkeyPatchedWSGIResponse":
    return client.post(
        f"/t/{task_id}/description/checklist/",
        {"item": item, "item_text": text, "checked": "true" if checked else "false"},
        headers=HTMX,
    )


def _alert(html: str) -> str:
    found = re.search(
        r'<div id="task-description-alert" role="alert"[^>]*>(.*?)</div>', html, flags=re.DOTALL
    )
    assert found is not None, "no alert region"
    assert '<span aria-hidden="true">!</span>' in found.group(1) or not found.group(1)
    without_icon = found.group(1).replace('<span aria-hidden="true">!</span>', "")
    return " ".join(re.sub(r"<[^>]+>", "", without_icon).split())


@pytest.mark.integration
@pytest.mark.django_db
class TestDescriptionChecklist:
    """K34: the description's checklist boxes post set_checklist_item, the
    same use case as the MCP tool; every other text keeps read-only boxes."""

    def test_the_modal_renders_the_description_boxes_enabled(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _describe(person, task_id, CHECKLIST)
        client.force_login(person)

        html = modal(client, task_id)

        assert _checklist(_description_body(html)) == [
            (
                {
                    "type": "checkbox",
                    "id": "task-description-check-0",
                    "data-index": "0",
                    "data-text": "Domain",
                    "aria-labelledby": "task-description-check-0-text",
                    "checked": "",
                },
                "Domain",
            ),
            (
                {
                    "type": "checkbox",
                    "id": "task-description-check-1",
                    "data-index": "1",
                    "data-text": "Use *case*",
                    "aria-labelledby": "task-description-check-1-text",
                },
                "Use",
            ),
        ]
        assert f'data-checklist-url="/t/{task_id}/description/checklist/"' in html
        assert _alert(html) == ""

    def test_checking_saves_the_markdown_and_answers_the_field(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _describe(person, task_id, CHECKLIST)
        client.force_login(person)

        response = _toggle(client, task_id, 1, "Use *case*", checked=True)

        assert response.status_code == 200
        html = response.content.decode()
        assert _stored(person, task_id)[1] == CHECKLIST.replace("- [ ] Use", "- [x] Use")
        assert _checklist(_description_body(html))[1][0].get("checked") == ""
        assert _status(html) == "Checked “Use case”."
        assert 'data-original="Release:' in html and "- [x] Use *case*" in html
        assert _alert(html) == ""
        assert "checked “Use case” in the description" in html  # the timeline, out of band
        [entry] = [e for e in timeline(task_id) if e[3].get("checklist_item")]
        assert entry[:2] == ("edited", Actor.person(person.id))

    def test_unchecking_says_so(self, client: Client, person: User, task_id: int) -> None:
        _describe(person, task_id, CHECKLIST)
        client.force_login(person)

        response = _toggle(client, task_id, 0, "Domain", checked=False)

        assert _status(response.content.decode()) == "Unchecked “Domain”."
        assert _stored(person, task_id)[1] == CHECKLIST.replace("- [x] Domain", "- [ ] Domain")

    def test_a_stale_item_is_a_409_with_the_latest_version(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _describe(person, task_id, CHECKLIST)
        client.force_login(person)
        _describe(person, task_id, CHECKLIST.replace("Use *case*", "Use case v2"))

        response = _toggle(client, task_id, 1, "Use *case*", checked=True)

        assert response.status_code == 409
        html = response.content.decode()
        assert _alert(html) == CONFLICT_ALERT
        assert _checklist(_description_body(html))[1][0]["data-text"] == "Use case v2"
        assert "task-modal-status" not in html
        assert _stored(person, task_id)[1] == CHECKLIST.replace("Use *case*", "Use case v2")

    def test_an_item_already_so_is_a_success_with_no_entry(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _describe(person, task_id, CHECKLIST)
        client.force_login(person)
        before = len(timeline(task_id))

        response = _toggle(client, task_id, 0, "Domain", checked=True)

        assert response.status_code == 200
        assert _status(response.content.decode()) == "Checked “Domain”."
        assert len(timeline(task_id)) == before

    def test_a_task_of_another_workspace_is_404(self, client: Client, task_id: int) -> None:
        outsider = MembershipFactory.create().user
        client.force_login(outsider)

        assert _toggle(client, task_id, 0, "Domain", checked=True).status_code == 404

    @pytest.mark.parametrize(
        "data",
        [
            {"item_text": "x", "checked": "true"},
            {"item": "-1", "item_text": "x", "checked": "true"},
            {"item": "0", "item_text": "x"},
            {"item": "0", "item_text": "x", "checked": "maybe"},
        ],
    )
    def test_bad_input_is_400(
        self, client: Client, person: User, task_id: int, data: dict[str, str]
    ) -> None:
        _describe(person, task_id, CHECKLIST)
        client.force_login(person)

        response = client.post(f"/t/{task_id}/description/checklist/", data, headers=HTMX)

        assert response.status_code == 400
        assert _stored(person, task_id)[1] == CHECKLIST

    def test_without_htmx_it_goes_back_to_the_modal(
        self, client: Client, person: User, task_id: int
    ) -> None:
        _describe(person, task_id, CHECKLIST)
        client.force_login(person)
        url = f"/t/{task_id}/description/checklist/"

        saved = client.post(url, {"item": 1, "item_text": "Use *case*", "checked": "true"})
        stale = client.post(url, {"item": 1, "item_text": "Old", "checked": "false"})

        assert (saved.status_code, saved["Location"]) == (302, f"/t/{task_id}/")
        assert (stale.status_code, stale["Location"]) == (302, f"/t/{task_id}/")
        assert _stored(person, task_id)[1] == CHECKLIST.replace("- [ ] Use", "- [x] Use")

    def test_comments_approvals_and_status_keep_read_only_boxes(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # Regression (approval 9, option A): only the description is clickable.
        workspace_id = person.membership.workspace_id
        _describe(person, task_id, CHECKLIST)
        add_comment.execute(workspace_id, task_id, "- [ ] comment", actor=Actor.person(person.id))
        agent = AgentFactory.create(workspace_id=workspace_id, name="Coder")
        assign_task.execute(workspace_id, task_id, Actor.agent(agent.id), actor=a_person())
        set_agent_status.execute(Actor.agent(agent.id), task_id, AgentStatus.WORKING, "- [x] st")
        _ask(person, task_id, "- [ ] approve?", "ask-k34")
        client.force_login(person)

        html = modal(client, task_id)

        timeline_boxes = _checklist(_timeline_html(html))
        assert [attrs for attrs, _ in timeline_boxes] == [
            {"type": "checkbox", "disabled": ""},
            {"type": "checkbox", "checked": "", "disabled": ""},
            {"type": "checkbox", "disabled": ""},
        ]
        others = [
            (attrs, text)
            for attrs, text in _checklist(html.replace(_description_body(html), ""))
            if attrs.get("type") == "checkbox"
        ]
        assert len(others) == 4  # the three above and the wait box's question
        assert all(attrs.get("disabled") == "" and "id" not in attrs for attrs, _ in others)
        assert html.count("data-index=") == 2  # the description's two items only

    def test_the_page_swaps_a_409_in_like_a_422(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # htmx 2 drops every 4xx by default; the first matching rule wins.
        client.force_login(person)
        response = client.get(f"/t/{task_id}/", follow=True)
        page = response.content.decode()

        config = re.search(r"<meta name=\"htmx-config\" content='([^']*)'>", page)
        assert config is not None
        rules = json.loads(config.group(1))["responseHandling"]
        first = next(rule for rule in rules if re.fullmatch(rule["code"], "409"))
        assert first == {"code": "409", "swap": True}

    def test_the_page_swaps_without_a_settle_delay(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K84.2: htmx waits 20 ms after every swap by default, for CSS
        # transitions the app does not have.
        client.force_login(person)
        page = client.get(f"/t/{task_id}/", follow=True).content.decode()

        config = re.search(r"<meta name=\"htmx-config\" content='([^']*)'>", page)
        assert config is not None
        assert json.loads(config.group(1)).get("defaultSettleDelay") == 0


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskModalLive:
    """GET /t/<id>/live/ (K38.4): what the open modal re-reads when the
    board changed under it."""

    def test_carries_every_live_part_of_the_modal(
        self, client: Client, person: User, task_id: int
    ) -> None:
        agent = AgentFactory.create(workspace_id=person.membership.workspace_id)
        add_comment.execute(
            person.membership.workspace_id, task_id, "On it", actor=Actor.agent(agent.id)
        )
        client.force_login(person)

        response = client.get(f"/t/{task_id}/live/")

        assert response.status_code == 200
        html = response.content.decode()
        for part in (
            "task-title-field",
            "task-column-name",
            "task-archived-note",
            "task-dependency-banner",
            "task-wait-slot",
            "task-description-field",
            "task-timeline",
            "assignees",
            "move-to",
            "task-archive",
            "task-labels",
        ):
            assert f'id="{part}"' in html, part
        assert "On it" in html

    def test_a_task_of_another_workspace_is_404_without_a_body(
        self, client: Client, person: User
    ) -> None:
        theirs = TaskFactory.create(title="Secret")
        client.force_login(person)

        # As live.js polls (HX-Request): a page load gets the 404 page.
        response = client.get(f"/t/{theirs.id}/live/", headers=HTMX)

        assert (response.status_code, response.content) == (404, b"")

    def test_does_not_use_up_a_flash_meant_for_the_next_page(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)
        client.post(f"/c/{todo_id(person, board_id)}/tasks/", {"title": ""})

        client.get(f"/t/{task_id}/live/")

        assert "Task title is required." in client.get(board_page(board_id)).content.decode()

    def test_a_prefetch_of_the_modal_leaves_the_flash_for_the_next_page(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        """K89.2: tasks/modal.js reads the modal ahead on hover
        (Purpose: prefetch); the flash belongs to what is shown next."""
        client.force_login(person)
        client.post(f"/c/{todo_id(person, board_id)}/tasks/", {"title": ""})

        html = client.get(
            f"/t/{task_id}/", headers={**HTMX, "Purpose": "prefetch"}
        ).content.decode()

        assert 'id="task-title-field"' in html
        assert "Task title is required." not in html
        assert "Task title is required." in client.get(board_page(board_id)).content.decode()

    def test_opening_the_modal_shows_and_uses_up_the_flash(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        client.force_login(person)
        client.post(f"/c/{todo_id(person, board_id)}/tasks/", {"title": ""})

        html = client.get(f"/t/{task_id}/", headers=HTMX).content.decode()

        assert "Task title is required." in html
        assert "Task title is required." not in client.get(board_page(board_id)).content.decode()

    def test_the_modal_names_its_live_url(self, client: Client, person: User, task_id: int) -> None:
        client.force_login(person)

        html = client.get(f"/t/{task_id}/", headers=HTMX).content.decode()

        assert f'data-live-url="/t/{task_id}/live/"' in html

    def test_anonymous_is_sent_to_login(self, client: Client) -> None:
        response = client.get("/t/1/live/")

        assert response.status_code == 302
        assert response["Location"] == "/login/?next=/t/1/live/"

    def test_the_modal_answer_buttons_name_their_request(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # live.js refocuses a control by this key: a replaced request's
        # Approve must not match the new one's (K38.4 review).
        request_id = _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        html = client.get(f"/t/{task_id}/live/").content.decode()

        assert f'data-live-key="modal-approve-{request_id}"' in html
        assert f'data-live-key="modal-reply-{request_id}"' in html


def _subtask(person: User, parent_id: int, title: str, column_index: int = 0) -> int:
    workspace_id = person.membership.workspace_id
    parent = get_task.execute(workspace_id, parent_id)
    column = list_columns.execute(workspace_id, parent.board_id)[column_index]
    return create_task.execute(
        workspace_id,
        column.id,
        TaskData(title=title),
        actor=Actor.person(person.id),
        parent_id=parent_id,
    ).id


def _modal(client: Client, task_id: int) -> str:
    return client.get(f"/t/{task_id}/", headers=HTMX).content.decode()


@pytest.mark.integration
@pytest.mark.django_db
class TestKeyInTheModal:
    """K68: the key next to the title; the stored title untouched. K307: shown
    once, in the sticky bar (K296), which stays in view while the body scrolls."""

    def test_shows_the_key_once_in_the_bar_and_names_the_dialog_with_it(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Call Acme")
        client.force_login(person)

        html = _modal(client, task)

        assert re.findall(r">S1<", html) == [">S1<"]
        assert '<span id="task-modal-key" class="task-modal-bar-key">S1</span>' in html
        assert re.search(r"<button[^>]*data-edit[^>]*>Call Acme</button></h2>", html)
        assert re.search(r'<dialog [^>]*aria-labelledby="task-modal-key task-modal-title"', html)

    def test_a_title_that_starts_with_the_key_shows_it_once_and_edits_in_full(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "S1 — Call Acme")
        client.force_login(person)

        html = _modal(client, task)

        assert re.findall(r">S1<", html) == [">S1<"]
        assert ">Call Acme</button></h2>" in html
        assert 'data-original="S1 — Call Acme"' in html
        assert 'value="S1 — Call Acme"' in html


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtasksInTheModal:
    def test_a_parent_shows_its_progress_list_legend_and_add_subtask(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K54 — Subtasks")
        doing = _subtask(person, parent, "K54.1 — Link", 1)
        done = _subtask(person, parent, "K54.2 — Board", -1)
        client.force_login(person)

        html = _modal(client, parent)

        section = html[html.index('id="task-subtasks"') :]
        section = section[: section.index("</section>")]
        assert "Subtasks: 1 of 2 done." in section
        assert "Done" in section and "Waiting on you" in section and "Not done" in section
        assert re.findall(r'href="/t/(\d+)/"[^>]*data-subtask-row', section) == [
            str(doing),
            str(done),
        ]
        assert f'action="/t/{parent}/subtasks/"' in section
        # AA: a field's border is --border-input (3.42:1), never --border-strong.
        assert re.search(r'id="task-subtask-title"[^>]*border-border-input', section)
        assert html.index('id="task-subtasks"') < html.index('id="task-activity-title"')

    def test_more_than_ten_subtasks_are_grouped_and_done_is_collapsed(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K70")
        for n in range(8):
            _subtask(person, parent, f"K70.{n}", 1)
        for n in range(8, 11):
            _subtask(person, parent, f"K70.{n}", -1)
        client.force_login(person)

        html = _modal(client, parent)

        assert 'role="group" aria-labelledby="task-subtasks-group-1"' in html
        assert re.search(r'aria-expanded="false" aria-controls="task-subtasks-done"', html)
        assert re.search(r'id="task-subtasks-done"[^>]*hidden', html)
        assert re.search(r">\s*Done <span", html)

    def test_add_subtask_creates_it_in_the_parents_column(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K54")
        client.force_login(person)

        response = client.post(f"/t/{parent}/subtasks/", {"title": "K54.1"}, headers=HTMX)

        assert response.status_code == 200
        html = response.content.decode()
        detail = get_task.execute(person.membership.workspace_id, parent)
        [child] = detail.subtasks
        assert (child.title, child.column_id) == ("K54.1", detail.column_id)
        assert html.lstrip().startswith('<section id="task-subtasks"')
        assert "Subtask added." in html

    def test_a_blank_subtask_title_comes_back_with_the_error(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K54")
        client.force_login(person)

        response = client.post(f"/t/{parent}/subtasks/", {"title": "  "}, headers=HTMX)

        assert response.status_code == 422
        assert "Task title is required." in response.content.decode()
        assert get_task.execute(person.membership.workspace_id, parent).subtasks == ()

    def test_a_subtask_shows_the_breadcrumb_and_its_parent_in_the_rail(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K54 — Subtasks")
        child = _subtask(person, parent, "K54.1")
        client.force_login(person)

        html = _modal(client, child)

        assert f'<a href="/t/{parent}/" hx-get="/t/{parent}/"' in html
        assert "Subtask of S1 · 0/1 done" in html
        rail = html[html.index('id="task-parent"') :]
        assert f'action="/t/{child}/parent/"' in rail
        assert ">Remove from parent</button>" in rail
        # One level deep: a subtask has no Subtasks section, only its slot.
        assert '<section id="task-subtasks" hidden></section>' in html

    def test_a_lone_task_picks_a_parent_and_can_remove_it(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K54")
        lone = _new_task(person, board_id, "Lone")
        client.force_login(person)
        picker = _modal(client, lone)
        assert f'<option value="{parent}">K54</option>' in picker
        assert re.search(r'id="task-parent-id"[^>]*border-border-input', picker)

        linked = client.post(f"/t/{lone}/parent/", {"parent_id": parent}, headers=HTMX)
        linked_parent = get_task.execute(person.membership.workspace_id, lone).parent
        removed = client.post(f"/t/{lone}/parent/", {"parent_id": ""}, headers=HTMX)

        assert linked.status_code == 200
        assert linked_parent is not None and linked_parent.id == parent
        assert "Subtask of S1" in linked.content.decode()
        assert removed.status_code == 200
        assert get_task.execute(person.membership.workspace_id, lone).parent is None

    def test_a_refused_parent_comes_back_with_the_domain_error(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K54")
        child = _subtask(person, parent, "K54.1")
        lone = _new_task(person, board_id, "Lone")
        client.force_login(person)

        response = client.post(f"/t/{lone}/parent/", {"parent_id": child}, headers=HTMX)

        assert response.status_code == 422
        assert "subtask itself" in response.content.decode()
        assert get_task.execute(person.membership.workspace_id, lone).parent is None

    def test_all_subtasks_done_offers_the_move_in_the_modal(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K54")
        _subtask(person, parent, "K54.1", -1)
        last = list_columns.execute(person.membership.workspace_id, board_id)[-1]
        client.force_login(person)

        html = _modal(client, parent)

        assert "All subtasks done" in html
        assert f">Move to {last.name}</button>" in html

    def test_without_js_the_forms_go_back_to_the_modal(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K54")
        lone = _new_task(person, board_id, "Lone")
        client.force_login(person)

        added = client.post(f"/t/{parent}/subtasks/", {"title": "K54.1"})
        linked = client.post(f"/t/{lone}/parent/", {"parent_id": parent})

        assert (added.status_code, added["Location"]) == (302, f"/t/{parent}/")
        assert (linked.status_code, linked["Location"]) == (302, f"/t/{lone}/")


def _saving_forms(html: str) -> dict[str, str]:
    """The modal's forms that say "Saving…" (K84.2), by what they save."""
    forms = re.findall(r"<form [^>]*>.*?</form>", html, flags=re.DOTALL)
    found = {}
    for form in forms:
        tag = form[: form.index(">") + 1]
        if 'data-inline-edit="title"' in tag:
            found["title"] = form
        elif 'data-inline-edit="description"' in tag:
            found["description"] = form
        elif 'id="move-to"' in tag:
            found["move"] = form
        elif 'id="comment-form"' in tag:
            found["comment"] = form
    return found


def _attached(person: User, task_id: int, name: str, content: bytes) -> AttachmentInfo:
    return add_attachment.execute(
        person.membership.workspace_id,
        task_id,
        name,
        content,
        limit=UI_MAX_BYTES,
        actor=Actor.person(person.pk),
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestSavingState:
    """K84.2: the title, description and "Move to" forms are marked for
    modal.js, which shows "Saving…" and aria-busy while they post. The
    comment box moved to the sending state of K164 (TestSendingState)."""

    def test_the_three_forms_are_marked_and_drop_a_second_send(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        forms = _saving_forms(modal(client, task_id))

        assert sorted(forms) == ["comment", "description", "move", "title"]
        for name in ("description", "move", "title"):
            tag = forms[name][: forms[name].index(">") + 1]
            assert " data-saving" in tag, name
            # htmx queues a second submit by default: a double click would
            # post twice.
            assert 'hx-sync="this:drop"' in tag, name
            assert forms[name].count("data-saving-label") == 1, name
        assert " data-saving" not in forms["comment"]

    def test_the_label_is_the_send_button_or_the_titles_hint(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        forms = _saving_forms(modal(client, task_id))

        assert re.search(r"<p [^>]*data-saving-label[^>]*>Enter to save", forms["title"])
        assert re.search(
            r'<button type="submit"[^>]*data-saving-label[^>]*>Save<', forms["description"]
        )
        assert re.search(r'<button type="submit"[^>]*data-saving-label[^>]*>Move<', forms["move"])


def _form_tag(form: str) -> str:
    return form[: form.index(">") + 1]


def _assert_sends(form: str, verb: str) -> None:
    """K164: tasks/sending.js runs the form's sending state from these."""
    tag = _form_tag(form)
    assert f'data-send="{verb}"' in tag
    assert 'hx-sync="this:drop"' in tag
    assert """hx-request='{"timeout": 10000}'""" in tag
    assert form.count("data-send-button") == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestSendingState:
    """K164 (option A): Add task, a card's Approve and the comment box share
    one sending state, run by tasks/sending.js from these marks."""

    def test_add_task_says_adding(self, client: Client, person: User, board_id: int) -> None:
        client.force_login(person)
        column_id = todo_id(person, board_id)

        html = client.get(board_page(board_id)).content.decode()

        form = re.search(rf'<form [^>]*hx-post="/c/{column_id}/tasks/".*?</form>', html, re.S)
        assert form is not None
        _assert_sends(form[0], "Adding…")
        assert f'data-column="{column_id}"' in _form_tag(form[0])

    def test_the_fresh_form_carries_the_new_cards_key(
        self, client: Client, person: User, board_id: int
    ) -> None:
        # sending.js reads it to say "Task S1 added." (K164).
        client.force_login(person)
        column_id = todo_id(person, board_id)

        html = client.post(
            f"/c/{column_id}/tasks/", {"title": "Call"}, headers=HTMX
        ).content.decode()

        key = get_task_card.execute(
            person.membership.workspace_id,
            list_tasks.execute(person.membership.workspace_id, board_id)[0].id,
        ).key
        assert f'data-task-created="{key}"' in _form_tag(html[html.index("<form ") :])

    def test_a_cards_approve_says_approving_and_keeps_its_button_enabled(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        # aria-disabled, not hx-disabled-elt: a disabled button drops focus.
        _ask(person, task_id, "Send it?", "e1")
        client.force_login(person)

        [box] = _wait_boxes(client.get(board_page(board_id)).content.decode())

        form = re.search(r"<form .*?</form>", box, re.S)
        assert form is not None
        _assert_sends(form[0], "Approving…")
        assert "data-send-approve" in _form_tag(form[0])
        assert "hx-disabled-elt" not in form[0]

    def test_the_comment_box_says_posting_also_after_an_invalid_post(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        _assert_sends(_comment_form(modal(client, task_id)), "Posting…")
        response = client.post(f"/t/{task_id}/comments/", {"text": "  "}, headers=HTMX)

        assert response.status_code == 422
        _assert_sends(_comment_form(response.content.decode()), "Posting…")


@pytest.mark.integration
@pytest.mark.django_db
class TestAttachmentDownload:
    """K85.2: GET /files/<id>/<name>, by session or MCP Bearer token."""

    def test_the_path_the_tools_give_is_the_route(self, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "my log.txt", b"hi")

        assert stored.path == reverse(
            "tasks:attachment", kwargs={"attachment_id": stored.id, "filename": "my log.txt"}
        )

    def test_a_person_of_the_workspace_downloads_text_as_an_attachment(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "build.log", b"line 1\n")
        client.force_login(person)

        response = client.get(stored.path)

        assert response.status_code == 200
        assert response.getvalue() == b"line 1\n"
        assert response["Content-Type"] == "text/plain; charset=utf-8"
        assert response["Content-Disposition"] == (
            "attachment; filename=\"build.log\"; filename*=UTF-8''build.log"
        )
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["Content-Security-Policy"] == "default-src 'none'; sandbox"
        assert response["Cache-Control"] == "private"

    def test_an_image_shows_inline_with_its_unicode_name(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "Relatório.png", PNG)
        client.force_login(person)

        response = client.get(stored.path)

        assert (response.status_code, response["Content-Type"]) == (200, "image/png")
        assert response["Content-Disposition"] == (
            "inline; filename=\"Relat_rio.png\"; filename*=UTF-8''Relat%C3%B3rio.png"
        )
        assert response.getvalue() == PNG

    def test_a_pdf_downloads_as_an_attachment(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "spec.pdf", b"%PDF-1.7\n%%EOF")
        client.force_login(person)

        response = client.get(stored.path)

        assert response["Content-Type"] == "application/pdf"
        assert response["Content-Disposition"].startswith("attachment;")

    @pytest.mark.parametrize("name", ["evil.html", "..%2F..%2Fetc%2Fpasswd", "x%0D%0ASet-Cookie"])
    def test_the_name_in_the_url_changes_nothing(
        self, client: Client, person: User, task_id: int, name: str
    ) -> None:
        stored = _attached(person, task_id, "build.log", b"ok")
        client.force_login(person)

        response = client.get(f"/files/{stored.id}/{name}")

        if response.status_code == 404:
            # An encoded "/" splits the name into segments: no route at all.
            assert "%2F" in name
            return
        assert (response.status_code, response["Content-Type"]) == (
            200,
            "text/plain; charset=utf-8",
        )
        assert response["Content-Disposition"].endswith("filename*=UTF-8''build.log")
        assert "Set-Cookie" not in response

    def test_a_person_of_another_workspace_gets_404(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        client.force_login(MembershipFactory.create(workspace=WorkspaceFactory.create()).user)

        assert client.get(stored.path).status_code == 404

    def test_a_removed_attachment_is_404(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        remove_attachment.execute(
            person.membership.workspace_id, stored.id, actor=Actor.person(person.pk)
        )
        client.force_login(person)

        assert client.get(stored.path).status_code == 404

    def test_an_unknown_id_is_404(self, client: Client, person: User) -> None:
        client.force_login(person)

        assert client.get(f"/files/{uuid.uuid4()}/a.png").status_code == 404

    def test_without_a_session_or_token_it_goes_to_the_login(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.png", PNG)

        response = client.get(stored.path)

        assert response.status_code == 302
        assert response["Location"].startswith("/login/?next=/files/")

    def test_an_mcp_token_of_the_workspace_downloads_it(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        token = issue_workspace_token.execute(
            person.membership.workspace_id, "CI", actor=Actor.person(person.pk)
        ).raw

        response = client.get(stored.path, headers={"Authorization": f"Bearer {token}"})

        assert response.status_code == 200
        assert response.getvalue() == PNG

    def test_an_agent_token_downloads_it_too(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        agent = AgentFactory.create(workspace_id=person.membership.workspace_id)
        token = generate_agent_token.execute(person.membership.workspace_id, agent.id)

        response = client.get(stored.path, headers={"Authorization": f"Bearer {token}"})

        assert response.status_code == 200

    @pytest.mark.parametrize("header", ["Bearer sym_not-a-token", "Bearer ", "Basic abc"])
    def test_a_bad_token_is_404_even_with_a_session(
        self, client: Client, person: User, task_id: int, header: str
    ) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        client.force_login(person)

        assert client.get(stored.path, headers={"Authorization": header}).status_code == 404

    def test_a_token_of_another_workspace_is_404(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        other = WorkspaceFactory.create()
        token = issue_workspace_token.execute(other.id, "CI", actor=a_person()).raw

        response = client.get(stored.path, headers={"Authorization": f"Bearer {token}"})

        assert response.status_code == 404

    def test_without_storage_it_answers_503(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        client.force_login(person)
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without):
            response = client.get(stored.path)

        assert response.status_code == 503

    def test_post_is_not_allowed(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        client.force_login(person)

        assert client.post(stored.path).status_code == 405


class _AttachmentRows(HTMLParser):
    """Each attachment row of the rail: its attributes and the tags that
    come before its name's link (the thumbnail or the icon)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: dict[str, dict[str, str | None]] = {}
        self.leading: dict[str, list[tuple[str, dict[str, str | None]]]] = {}
        self._row: str | None = None
        self._past_leading = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        if tag == "li" and "data-attachment" in found:
            self._row = str(found["data-attachment"])
            self.rows[self._row] = found
            self.leading[self._row] = []
            self._past_leading = False
        elif self._row is not None and not self._past_leading:
            if tag == "span" and found.get("class", "") and "flex-1" in str(found["class"]):
                self._past_leading = True
            elif tag in ("img", "span"):
                self.leading[self._row].append(
                    (tag, {k: v for k, v in found.items() if k != "aria-hidden"})
                )


def _rows(html: str) -> _AttachmentRows:
    parser = _AttachmentRows()
    parser.feed(html)
    return parser


def _attachment_row(html: str, attachment: AttachmentInfo) -> dict[str, str | None]:
    return _rows(html).rows[str(attachment.id)]


def _row_children(html: str, attachment: AttachmentInfo) -> list[tuple[str, dict[str, str | None]]]:
    return _rows(html).leading[str(attachment.id)]


class _RowLinks(HTMLParser):
    """The links of each attachment row before its ⋯ menu (the thumbnail or
    icon, then the name), attributes as a dict without `class`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: dict[str, list[dict[str, str | None]]] = {}
        self._row: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        if tag == "li" and "data-attachment" in found:
            self._row = str(found["data-attachment"])
            self.links[self._row] = []
        elif tag == "details":
            self._row = None
        elif tag == "a" and self._row is not None:
            self.links[self._row].append({k: v for k, v in found.items() if k != "class"})


def _row_links(html: str, attachment: AttachmentInfo) -> list[dict[str, str | None]]:
    parser = _RowLinks()
    parser.feed(html)
    return parser.links[str(attachment.id)]


def _upload(name: str, content: bytes) -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="application/octet-stream")


def _image_links(html: str) -> list[tuple[dict[str, str], str]]:
    """Each `<a>` around an `<img>`: its attributes (nh3 orders them per
    process, so a dict) and what follows the image inside the link."""
    return [
        (dict(re.findall(r'([a-z-]+)="([^"]*)"', attrs)), after)
        for attrs, after in re.findall(r"<a ([^>]*)><img [^>]*>(.*?)</a>", html, flags=re.DOTALL)
    ]


@pytest.mark.integration
@pytest.mark.django_db
class TestAttachmentImagesInMarkdown:
    """K100: an attachment image in the Markdown opens in a new tab."""

    def _new_tab(self, image: AttachmentInfo) -> list[tuple[dict[str, str], str]]:
        return [
            (
                {"href": image.path, "target": "_blank", "rel": "noopener noreferrer"},
                '<span class="sr-only">(opens in new tab)</span>',
            )
        ]

    def test_in_the_description(self, client: Client, person: User, task_id: int) -> None:
        image = _attached(person, task_id, "a.png", PNG)
        _describe(person, task_id, f"See ![a.png]({image.path})")
        client.force_login(person)

        body = _description_body(modal(client, task_id))

        assert _image_links(body) == self._new_tab(image)

    def test_in_a_comment(self, client: Client, person: User, task_id: int) -> None:
        image = _attached(person, task_id, "a.png", PNG)
        add_comment.execute(
            person.membership.workspace_id,
            task_id,
            f"See ![a.png]({image.path})",
            actor=Actor.person(person.id),
        )
        client.force_login(person)

        [body] = _comment_bodies(_timeline_html(modal(client, task_id)))

        assert _image_links(body) == self._new_tab(image)


@pytest.mark.integration
@pytest.mark.django_db
class TestAttachmentsInTheModal:
    """K85.3: the modal's Attachments block, upload and remove."""

    def test_the_modal_lists_the_files_with_size_author_and_menu(
        self, client: Client, person: User, task_id: int
    ) -> None:
        person.first_name, person.last_name = "Ana", "Lima"
        person.save()
        stored = _attached(person, task_id, "build.log", b"x" * 2048)
        client.force_login(person)

        html = modal(client, task_id)

        assert "Attachments (1)" in html
        assert f'href="{stored.path}"' in html
        assert "2.0\xa0KB · Ana Lima ·" in html
        assert 'aria-label="Actions for build.log"' in html
        assert f'data-copy-link="{stored.path}"' in html
        assert 'hx-confirm="Remove build.log?"' in html
        assert "+ Attach file" in html
        assert 'type="file" name="file" multiple' in html

    def test_the_description_and_comment_boxes_take_pasted_or_dropped_images(
        self, client: Client, person: User, task_id: int
    ) -> None:
        """K91.3: tasks/attachments.js uploads images pasted or dropped on
        these textareas and says what went wrong in the alert under each."""
        client.force_login(person)

        html = modal(client, task_id)

        for textarea_id in ("task-description-input", "comment-text"):
            tag = re.search(rf'<textarea id="{textarea_id}"[^>]*>', html)
            assert tag and " data-image-upload" in tag.group(0), textarea_id
            alert = re.search(
                rf'<p id="{textarea_id}-upload-alert" role="alert" data-upload-alert[^>]*></p>',
                html,
            )
            assert alert, textarea_id

    def test_without_storage_the_button_gives_way_to_a_note(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without):
            html = modal(client, task_id)

        assert "Attachments are not configured." in html
        assert "+ Attach file" not in html
        assert "data-attach-form" not in html

    def test_upload_attaches_as_the_person_and_answers_the_block(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/", {"file": _upload("../shot.png", PNG)}, headers=HTMX
        )

        assert response.status_code == 200
        [stored] = list_attachments.execute(person.membership.workspace_id, task_id)
        assert (stored.filename, stored.content_type, stored.uploaded_by.id) == (
            "shot.png",
            "image/png",
            person.pk,
        )
        html = response.content.decode()
        assert html.startswith('<section id="attachments"') or 'id="attachments"' in html
        assert "Attachments (1)" in html
        assert 'id="task-timeline" hx-swap-oob' in html
        assert timeline(task_id)[-1][0] == "attached"

    def test_a_single_upload_names_the_new_attachment_and_its_markdown(
        self, client: Client, person: User, task_id: int
    ) -> None:
        """K91: the paste/drop script finds the new row by this id and reads
        the Markdown to insert from it (an id is ASCII; a name may not be)."""
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/", {"file": _upload('Relatório "1".png', PNG)}, headers=HTMX
        )

        [stored] = list_attachments.execute(person.membership.workspace_id, task_id)
        assert response["X-Attachment-Id"] == str(stored.id)
        row = _attachment_row(response.content.decode(), stored)
        assert row["data-markdown"] == stored.markdown
        assert stored.markdown == f'![Relatório "1".png]({stored.path})'

    def test_several_files_at_once_name_none_in_the_header(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        files = [_upload("a.txt", b"hello"), _upload("b.png", PNG)]

        response = client.post(f"/t/{task_id}/attachments/", {"file": files}, headers=HTMX)

        assert response.status_code == 200
        assert "X-Attachment-Id" not in response
        stored = list_attachments.execute(person.membership.workspace_id, task_id)
        html = response.content.decode()
        assert [_attachment_row(html, a)["data-markdown"] for a in stored] == [
            f"[a.txt]({stored[0].path})",
            f"![b.png]({stored[1].path})",
        ]

    def test_a_refused_single_upload_names_no_attachment(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/", {"file": _upload("evil.png", b"<html>")}, headers=HTMX
        )

        assert response.status_code == 422
        assert "X-Attachment-Id" not in response

    def test_images_show_a_thumbnail_and_other_files_an_icon(
        self, client: Client, person: User, task_id: int
    ) -> None:
        images = [
            _attached(person, task_id, "a.png", PNG),
            _attached(person, task_id, "b.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 16),
            _attached(person, task_id, "c.gif", b"GIF89a" + b"\x00" * 16),
            _attached(person, task_id, "d.webp", b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 16),
        ]
        others = [
            _attached(person, task_id, "e.pdf", b"%PDF-1.7\n" + b"\x00" * 16),
            _attached(person, task_id, "f.log", b"ok"),
        ]
        client.force_login(person)

        html = modal(client, task_id)

        for image in images:
            assert _row_children(html, image) == [
                ("img", {
                    "src": image.path, "alt": "", "loading": "lazy", "width": "32",
                    "height": "32",
                    "class": "h-8 w-8 flex-none rounded-[6px] border border-border bg-surface-2"
                    " object-cover",
                }),
            ]  # fmt: skip
        for other in others:
            [(tag, attrs)] = _row_children(html, other)
            assert (tag, "data-attachment-icon" in attrs) == ("span", True)

    @pytest.mark.parametrize(
        ("name", "content"), [("a.png", PNG), ("e.pdf", b"%PDF-1.7\n" + b"\x00" * 16)]
    )
    def test_any_file_opens_its_preview_from_its_name_and_its_thumbnail(
        self, client: Client, person: User, task_id: int, name: str, content: bytes
    ) -> None:
        # K308.2: the preview page without JS; tasks/viewer.js opens it over
        # the card instead. Download stays in the ⋯ menu.
        stored = _attached(person, task_id, name, content)
        client.force_login(person)

        html = modal(client, task_id)

        preview = {"href": f"{stored.path}/preview", "data-preview-link": str(stored.id)}
        assert _row_links(html, stored) == [
            {**preview, "tabindex": "-1", "aria-hidden": "true"},
            {**preview, "title": name},
        ]
        assert f'title="{name}">{name}</a>' in html
        assert f'<a href="{stored.path}" download' in html

    def test_a_markdown_file_opens_beside_the_card(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K360.1: tasks/beside.js opens a .md next to the card instead of the
        # viewer over it; any other file keeps the viewer.
        plan = _attached(person, task_id, "plan.md", b"# Plan\n")
        log = _attached(person, task_id, "deploy.log", b"step one\n")
        client.force_login(person)

        html = modal(client, task_id)

        assert [("data-open-beside" in link) for link in _row_links(html, plan)] == [True, True]
        assert [("data-open-beside" in link) for link in _row_links(html, log)] == [False, False]

    def test_several_files_at_once_and_one_refused(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        files = [_upload("a.txt", b"hello"), _upload("evil.png", b"<html><script>x</script>")]

        response = client.post(f"/t/{task_id}/attachments/", {"file": files}, headers=HTMX)

        assert response.status_code == 422
        assert "X-Attachment-Id" not in response
        html = response.content.decode()
        assert 'role="alert"' in html
        assert "evil.png: This file type is not allowed." in html
        names = [
            a.filename for a in list_attachments.execute(person.membership.workspace_id, task_id)
        ]
        assert names == ["a.txt"]

    @pytest.mark.parametrize(
        ("name", "content", "content_type"),
        [("clip.mp4", MP4, "video/mp4"), ("song.mp3", MP3, "audio/mpeg")],
    )
    def test_video_and_audio_are_accepted_by_their_bytes(
        self,
        client: Client,
        person: User,
        task_id: int,
        name: str,
        content: bytes,
        content_type: str,
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/", {"file": _upload(name, content)}, headers=HTMX
        )

        assert response.status_code == 200
        [stored] = list_attachments.execute(person.membership.workspace_id, task_id)
        assert (stored.filename, stored.content_type) == (name, content_type)

    def test_html_is_accepted_by_its_name(self, client: Client, person: User, task_id: int) -> None:
        # K312: kept as text/html, framed only in a sandbox (/sandbox).
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/",
            {"file": _upload("report.html", b"<!DOCTYPE html><script>x</script>")},
            headers=HTMX,
        )

        assert response.status_code == 200
        [stored] = list_attachments.execute(person.membership.workspace_id, task_id)
        assert (stored.filename, stored.content_type) == ("report.html", "text/html; charset=utf-8")

    def test_a_file_renamed_to_mp4_without_its_signature_is_refused(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K311 criterion 3: the name never decides the type.
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/",
            {"file": _upload("clip.mp4", b"<html><script>x</script>")},
            headers=HTMX,
        )

        assert response.status_code == 422
        assert "clip.mp4: This file type is not allowed." in response.content.decode()
        assert list_attachments.execute(person.membership.workspace_id, task_id) == []

    def test_a_file_over_10_mb_is_refused(self, client: Client, person: User, task_id: int) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/",
            {"file": _upload("big.log", b"a" * (UI_MAX_BYTES + 1))},
            headers=HTMX,
        )

        assert response.status_code == 422
        assert "big.log: File too large (max 10 MB)." in response.content.decode()
        assert list_attachments.execute(person.membership.workspace_id, task_id) == []

    def test_a_request_far_over_10_mb_is_refused_before_reading_its_files(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/",
            {"file": _upload("huge.log", b"a" * (MAX_UPLOAD_REQUEST_BYTES + 1))},
            headers=HTMX,
        )

        assert response.status_code == 413
        assert "File too large (max 10 MB)." in response.content.decode()
        assert list_attachments.execute(person.membership.workspace_id, task_id) == []

    def test_a_unicode_digit_content_length_is_not_a_server_error(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K192: "²".isdigit() is True and int("²") raised, a 500. Django
        # itself reads such a length as 0, so no file arrives.
        client.force_login(person)
        client.raise_request_exception = False

        response = client.post(
            f"/t/{task_id}/attachments/",
            {"file": _upload("small.log", b"a")},
            headers=HTMX,
            CONTENT_LENGTH="²",
        )

        assert response.status_code == 422
        assert list_attachments.execute(person.membership.workspace_id, task_id) == []

    def test_exactly_10_mb_is_accepted(self, client: Client, person: User, task_id: int) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/",
            {"file": _upload("edge.log", b"a" * UI_MAX_BYTES)},
            headers=HTMX,
        )

        assert response.status_code == 200

    def test_no_file_chosen(self, client: Client, person: User, task_id: int) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/attachments/", {}, headers=HTMX)

        assert response.status_code == 422
        assert "Choose a file to attach." in response.content.decode()

    def test_without_storage_the_upload_answers_503(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without):
            response = client.post(
                f"/t/{task_id}/attachments/", {"file": _upload("a.png", PNG)}, headers=HTMX
            )

        assert response.status_code == 503
        assert "Attachments are not configured on this server." in response.content.decode()

    def test_without_js_it_goes_back_to_the_modal_with_the_errors(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/attachments/", {"file": _upload("evil.svg", b"<svg onload=x>")}
        )

        assert (response.status_code, response["Location"]) == (302, f"/t/{task_id}/")
        assert [str(m) for m in get_messages(response.wsgi_request)] == [
            "evil.svg: This file type is not allowed. Allowed: PNG, JPEG, GIF, WebP, PDF, "
            "ZIP, MP4, M4A, WebM, MP3, OGG, WAV, "
            "UTF-8 HTML named .html or .htm, "
            "and UTF-8 text named .txt, .log, .csv, .json or .md."
        ]

    def test_a_task_of_another_workspace_is_404(self, client: Client, task_id: int) -> None:
        client.force_login(MembershipFactory.create(workspace=WorkspaceFactory.create()).user)

        response = client.post(
            f"/t/{task_id}/attachments/", {"file": _upload("a.png", PNG)}, headers=HTMX
        )

        assert response.status_code == 404

    def test_remove_takes_it_off_the_list(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        client.force_login(person)

        response = client.post(f"/t/{task_id}/attachments/{stored.id}/remove/", headers=HTMX)

        assert response.status_code == 200
        assert "Attachments (0)" in response.content.decode()
        assert list_attachments.execute(person.membership.workspace_id, task_id) == []
        assert timeline(task_id)[-1][0] == "attachment_removed"

    def test_removing_one_already_removed_says_so(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        remove_attachment.execute(
            person.membership.workspace_id, stored.id, actor=Actor.person(person.pk)
        )
        client.force_login(person)

        response = client.post(f"/t/{task_id}/attachments/{stored.id}/remove/", headers=HTMX)

        # K395.4: a missing id in the URL is 404 before the view, like one on
        # a board out of reach; the board's toast offers "Refresh board".
        assert (response.status_code, response.content) == (404, b"")

    def test_another_workspaces_attachment_cannot_be_removed(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.png", PNG)
        intruder = MembershipFactory.create(workspace=WorkspaceFactory.create()).user
        their_task = TaskFactory.create(column__board__workspace=intruder.membership.workspace)
        client.force_login(intruder)

        response = client.post(f"/t/{their_task.id}/attachments/{stored.id}/remove/", headers=HTMX)

        assert response.status_code == 404
        assert [
            a.id for a in list_attachments.execute(person.membership.workspace_id, task_id)
        ] == [stored.id]

    def test_the_card_shows_a_paperclip_with_the_count(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        _attached(person, task_id, "a.png", PNG)
        _attached(person, task_id, "b.txt", b"hi")
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        assert '<span class="sr-only"> attachments</span>' in html
        assert "data-attachment-count" in html


MARKDOWN_TABLE = (
    "Proof:\n\n"
    "| Check | Result | Runs |\n"
    "|:---|:---:|---:|\n"
    "| `pytest` | **green** | [42](https://ci.example/42) |\n"
    "| lint | <script>alert(1)</script> | 1 |"
)


def _assert_rendered_table(html: str) -> None:
    """MARKDOWN_TABLE as a table in its scroll box, never as raw pipes."""
    [box] = re.findall(r'<div class="md-table"[^>]*>(.*?)</div>', html, flags=re.DOTALL)
    assert re.search(r'<div class="md-table"[^>]*\btabindex="0"', html)
    assert box.startswith("<table>") and box.endswith("</table>")
    assert '<th class="md-align-left">Check</th>' in box
    assert '<th class="md-align-center">Result</th>' in box
    assert '<td class="md-align-left"><code>pytest</code></td>' in box
    assert '<td class="md-align-center"><strong>green</strong></td>' in box
    assert (
        '<td class="md-align-right"><a href="https://ci.example/42" target="_blank"'
        ' rel="noopener noreferrer">42<span class="sr-only">(opens in new tab)</span></a></td>'
    ) in box
    assert '<td class="md-align-center">&lt;script&gt;alert(1)&lt;/script&gt;</td>' in box
    assert "|---" not in html and "<script>" not in html and "style=" not in box


@pytest.mark.integration
@pytest.mark.django_db
class TestMarkdownTables:
    """K199: a GFM table renders as a table on every surface that renders
    Markdown, both on load and in the fragment a save swaps in."""

    def test_a_comment_table_renders_in_the_timeline(
        self, client: Client, person: User, task_id: int
    ) -> None:
        add_comment.execute(
            person.membership.workspace_id, task_id, MARKDOWN_TABLE, actor=Actor.person(person.id)
        )
        client.force_login(person)

        [body] = _comment_bodies(_timeline_html(modal(client, task_id)))

        _assert_rendered_table(body)

    def test_posting_a_table_comment_swaps_in_the_rendered_table_and_stores_the_source(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/comments/", {"text": MARKDOWN_TABLE}, headers=HTMX)

        [body] = _comment_bodies(_timeline_html(response.content.decode()))
        _assert_rendered_table(body)
        entry = list_activity.execute(person.membership.workspace_id, task_id)[-1]
        assert (entry.kind, entry.text) == ("comment", MARKDOWN_TABLE)

    def test_a_description_table_renders_in_the_modal_and_after_a_save(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        saved = client.post(f"/t/{task_id}/edit/", {"description": MARKDOWN_TABLE}, headers=HTMX)

        _assert_rendered_table(_description_body(saved.content.decode()))
        _assert_rendered_table(_description_body(modal(client, task_id)))
        assert _stored(person, task_id)[1] == MARKDOWN_TABLE

    def test_an_approval_question_table_renders_in_the_bubble_and_the_wait_box(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        sdr = AgentFactory.create(workspace_id=workspace_id)
        request_approval.execute(
            Actor.agent(sdr.id), workspace_id, task_id, MARKDOWN_TABLE, "Send", "e-table"
        )
        client.force_login(person)

        html = modal(client, task_id)

        _assert_rendered_table(_bubble(_timeline_html(html), "approval_requested"))
        [box] = _wait_boxes(html)
        _assert_rendered_table(box)

    def test_an_agents_status_message_table_renders_under_its_sentence(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        coder = AgentFactory.create(workspace_id=workspace_id)
        assign_task.execute(
            workspace_id, task_id, Actor.agent(coder.id), actor=Actor.agent(coder.id)
        )
        set_agent_status.execute(
            Actor.agent(coder.id), task_id, AgentStatus.STOPPED, MARKDOWN_TABLE
        )
        client.force_login(person)

        event = _bubble(_timeline_html(modal(client, task_id)), "status_changed")

        _assert_rendered_table(event)


def _depends_on(person: User, task_id: int) -> list[str]:
    detail = get_task.execute(person.membership.workspace_id, task_id)
    return [dependency.key for dependency in detail.depends_on]


def _dependencies_block(html: str) -> str:
    start = html.index('<section id="task-dependencies"')
    return html[start : html.index("</section>", start)]


def _chip(kind: str, name: str, extra: str = "") -> str:
    return f'<span class="mention mention-{kind}{extra}"><span class="mention-av"></span>{name}'


@pytest.mark.integration
@pytest.mark.django_db
class TestDependenciesInTheModal:
    """K212.1: the rail's "Depends on" block, through set_task_dependencies."""

    def test_the_picker_offers_the_open_tasks_by_column(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        client.force_login(person)

        block = _dependencies_block(_modal(client, task))

        assert f'action="/t/{task}/dependencies/"' in block
        assert '<option value="">Add dependency…</option>' in block
        assert re.search(
            rf'<optgroup label="[^"]+"><option value="{build}">S2 Build</option>', block
        )
        assert f'<option value="{task}">' not in block

    def test_a_person_adds_a_dependency_and_sees_it_with_its_column(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        client.force_login(person)

        response = client.post(
            f"/t/{task}/dependencies/", {"depends_on": ["", build]}, headers=HTMX
        )

        html = response.content.decode()
        assert response.status_code == 200
        assert _depends_on(person, task) == ["S2"]
        block = _dependencies_block(html)
        assert '<span class="font-semibold">S2</span> Build' in block
        assert re.search(r'text-text-2">In [^<]+</span>', block)
        assert 'aria-label="Remove dependency on S2"' in block
        assert "Dependencies saved." in html
        assert "made this depend on S2 “Build”" in html

    def test_a_done_dependency_reads_done(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        workspace_id = person.membership.workspace_id
        last = list_columns.execute(workspace_id, board_id)[-1]
        move_task.execute(workspace_id, build, last.id, 0, actor=Actor.person(person.id))
        set_task_dependencies.execute(workspace_id, task, [build], actor=Actor.person(person.id))
        client.force_login(person)

        block = _dependencies_block(_modal(client, task))

        assert '<span class="block text-xs text-text-3">Done</span>' in block

    def test_the_cross_posts_the_others_and_removes_it(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        spec = _new_task(person, board_id, "Spec")
        workspace_id = person.membership.workspace_id
        set_task_dependencies.execute(
            workspace_id, task, [build, spec], actor=Actor.person(person.id)
        )
        client.force_login(person)
        block = _dependencies_block(_modal(client, task))
        remove_build = block[: block.index('aria-label="Remove dependency on S2"')]
        remove_build = remove_build[remove_build.rindex("<form") :]
        assert f'<input type="hidden" name="depends_on" value="{spec}">' in remove_build
        assert f'value="{build}"' not in remove_build

        response = client.post(f"/t/{task}/dependencies/", {"depends_on": [spec]}, headers=HTMX)

        assert response.status_code == 200
        assert _depends_on(person, task) == ["S3"]
        assert "made this no longer depend on S2 “Build”" in response.content.decode()

    def test_a_cycle_comes_back_with_the_domain_error(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        workspace_id = person.membership.workspace_id
        set_task_dependencies.execute(workspace_id, build, [task], actor=Actor.person(person.id))
        client.force_login(person)

        response = client.post(f"/t/{task}/dependencies/", {"depends_on": [build]}, headers=HTMX)

        assert response.status_code == 422
        html = response.content.decode()
        assert "S2 already depends on S1, directly or through other tasks" in html
        assert 'aria-describedby="task-dependencies-error"' in html
        assert _depends_on(person, task) == []

    def test_its_own_parent_is_refused_with_the_message(
        self, client: Client, person: User, board_id: int
    ) -> None:
        parent = _new_task(person, board_id, "K54")
        child = _subtask(person, parent, "K54.1")
        client.force_login(person)

        response = client.post(f"/t/{child}/dependencies/", {"depends_on": [parent]}, headers=HTMX)

        assert response.status_code == 422
        assert "cannot depend on its own parent" in response.content.decode()

    def test_not_an_id_is_a_bad_request(self, client: Client, person: User, board_id: int) -> None:
        task = _new_task(person, board_id, "Ship")
        client.force_login(person)

        response = client.post(f"/t/{task}/dependencies/", {"depends_on": ["S2"]}, headers=HTMX)

        assert response.status_code == 400

    def test_without_js_it_goes_back_to_the_modal_with_a_flash(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        client.force_login(person)

        refused = client.post(f"/t/{task}/dependencies/", {"depends_on": [task]})
        cleared = client.post(f"/t/{task}/dependencies/", {})

        assert (refused.status_code, refused["Location"]) == (302, f"/t/{task}/")
        assert (cleared.status_code, cleared["Location"]) == (302, f"/t/{task}/")
        flashes = [str(m) for m in get_messages(cleared.wsgi_request)]
        assert flashes == ["A task cannot depend on itself.", "Dependencies saved."]

    def test_a_task_of_another_workspace_is_not_found(
        self, client: Client, person: User, board_id: int
    ) -> None:
        foreign = TaskFactory.create()
        client.force_login(person)

        response = client.post(f"/t/{foreign.pk}/dependencies/", {}, headers=HTMX)

        assert response.status_code == 404


def _board_card(html: str, task_id: int) -> str:
    start = html.index(f'id="board-card-{task_id}"')
    return html[html.rindex("<article", 0, start) : html.index("</article>", start)]


def _dependency_chip(html: str) -> str:
    """The card's dependency chip, from its state to its text."""
    match = re.search(r'data-dependency-chip="(\w+)".*?<span>([^<]*)</span>', html, re.S)
    return "" if match is None else f"{match[1]}: {match[2]}"


def _banner(html: str) -> str:
    start = html.index('id="task-dependency-banner"')
    return html[start : html.index("</div>", start)]


def _to_last_column(person: User, board_id: int, task_id: int) -> None:
    workspace_id = person.membership.workspace_id
    last = list_columns.execute(workspace_id, board_id)[-1]
    move_task.execute(workspace_id, task_id, last.id, 0, actor=Actor.person(person.id))


def _depend(person: User, task_id: int, ids: list[int]) -> None:
    set_task_dependencies.execute(
        person.membership.workspace_id, task_id, ids, actor=Actor.person(person.id)
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestDependencyIndicators:
    """K212.3: the board card's chip, the detail's banner and "Blocks"."""

    def test_a_blocked_card_shows_a_grey_chip_and_tells_screen_readers(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        _depend(person, task, [build])
        client.force_login(person)

        html = client.get(board_page(board_id)).content.decode()

        card = _board_card(html, task)
        assert _dependency_chip(card) == "blocked: Blocked by S2"
        assert '<span class="sr-only">. Blocked by S2</span></a>' in card
        assert _dependency_chip(_board_card(html, build)) == ""

    def test_the_chip_leaves_the_card_once_every_dependency_is_done(
        self, client: Client, person: User, board_id: int
    ) -> None:
        # K288: the green "S2, S3 done" chip (K212.3) is gone; a card whose
        # dependencies are all done looks like one without any.
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        spec = _new_task(person, board_id, "Spec")
        _depend(person, task, [build, spec])
        _to_last_column(person, board_id, build)
        client.force_login(person)

        half = _board_card(client.get(board_page(board_id)).content.decode(), task)
        _to_last_column(person, board_id, spec)
        done = _board_card(client.get(board_page(board_id)).content.decode(), task)

        assert _dependency_chip(half) == "blocked: Blocked by S3 · 1/2 done"
        assert _dependency_chip(done) == ""
        assert "data-dependency-chip" not in done
        assert "S2" not in done and "S3" not in done

    def test_a_done_dependency_stays_listed_in_the_detail(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        _depend(person, task, [build])
        _to_last_column(person, board_id, build)
        client.force_login(person)

        block = _dependencies_block(_modal(client, task))

        assert '<span class="font-semibold">S2</span> Build' in block
        assert '<span class="block text-xs text-text-3">Done</span>' in block

    def test_a_card_in_the_last_column_shows_no_dependency_chip(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        # K212.2: a blocked task cannot move right, so it reaches the last
        # column first and gets the open dependency there.
        _to_last_column(person, board_id, task)
        _depend(person, task, [build])
        client.force_login(person)

        card = _board_card(client.get(board_page(board_id)).content.decode(), task)

        assert _dependency_chip(card) == ""
        assert "Blocked by" not in card

    def test_the_detail_shows_a_banner_only_while_blocked(
        self, client: Client, person: User, board_id: int
    ) -> None:
        # K288: no green "Ready: S2 is done." banner once it is done; the
        # "Depends on" list keeps it, discreet.
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        _depend(person, task, [build])
        client.force_login(person)
        last = list_columns.execute(person.membership.workspace_id, board_id)[-1]

        blocked = _banner(_modal(client, task))
        _to_last_column(person, board_id, build)
        modal = _modal(client, task)

        assert (
            f"Blocked by <strong>S2</strong>. This task can move right once it reaches "
            f"{last.name}." in blocked
        )
        assert '<div id="task-dependency-banner" class="empty:hidden"></div>' in modal

    def test_several_open_dependencies_read_in_the_plural(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        spec = _new_task(person, board_id, "Spec")
        _depend(person, task, [build, spec])
        client.force_login(person)

        banner = _banner(_modal(client, task))

        assert "Blocked by <strong>S2, S3</strong>. This task can move right once they" in banner

    def test_without_dependencies_the_banner_slot_is_empty(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        client.force_login(person)

        html = _modal(client, task)

        assert '<div id="task-dependency-banner" class="empty:hidden"></div>' in html

    def test_the_task_depended_on_shows_what_it_blocks(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        _depend(person, task, [build])
        client.force_login(person)

        block = _dependencies_block(_modal(client, build))

        assert '<p class="text-xs text-text-2" data-blocks>Blocks S1</p>' in block

    def test_a_removed_dependency_leaves_no_chip_nor_banner(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        _depend(person, task, [build])
        _to_last_column(person, board_id, build)
        client.force_login(person)

        response = client.post(f"/t/{task}/dependencies/", {}, headers=HTMX)
        card = _board_card(client.get(board_page(board_id)).content.decode(), task)

        assert (
            '<div id="task-dependency-banner" class="empty:hidden" hx-swap-oob="true"></div>'
            in (response.content.decode())
        )
        assert _dependency_chip(card) == ""

    def test_an_archived_dependency_leaves_the_card_the_detail_and_get_task(
        self, client: Client, person: User, board_id: int
    ) -> None:
        # K277: a dependency done and then archived (Pronto keeps 10) showed
        # "S2 done" on the card for good; once archived it is gone.
        workspace_id = person.membership.workspace_id
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        _depend(person, task, [build])
        _to_last_column(person, board_id, build)
        archive_task.execute(workspace_id, build, actor=Actor.person(person.id))
        client.force_login(person)

        card = _board_card(client.get(board_page(board_id)).content.decode(), task)
        modal = _modal(client, task)

        assert _dependency_chip(card) == ""
        assert '<div id="task-dependency-banner" class="empty:hidden"></div>' in modal
        assert "S2" not in _dependencies_block(modal)
        assert get_task.execute(workspace_id, task).depends_on == ()

    def test_an_archived_dependency_not_done_still_shows_blocked(
        self, client: Client, person: User, board_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        _depend(person, task, [build])
        archive_task.execute(workspace_id, build, actor=Actor.person(person.id))
        client.force_login(person)

        card = _board_card(client.get(board_page(board_id)).content.decode(), task)

        assert _dependency_chip(card) == "blocked: Blocked by S2"

    def test_setting_dependencies_redraws_the_banner_out_of_band(
        self, client: Client, person: User, board_id: int
    ) -> None:
        task = _new_task(person, board_id, "Ship")
        build = _new_task(person, board_id, "Build")
        client.force_login(person)

        response = client.post(f"/t/{task}/dependencies/", {"depends_on": [build]}, headers=HTMX)

        html = response.content.decode()
        assert '<div id="task-dependency-banner" class="empty:hidden" hx-swap-oob="true">' in html
        assert "Blocked by <strong>S2</strong>" in _banner(html)


@pytest.mark.integration
@pytest.mark.django_db
class TestMentionChips:
    """K115.1: a mention shows as a chip with the current name, in comments
    and in the description, wherever the modal draws them."""

    def test_a_comment_shows_the_agent_by_its_current_name(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", color="orange")
        add_comment.execute(
            workspace_id, task_id, f"Ask @[Old label](agent:{design.id})", actor=a_person()
        )
        client.force_login(person)

        [body] = _comment_bodies(_timeline_html(modal(client, task_id)))

        assert _chip("agent", "Design", " mention-c-orange") in body
        assert "Old label" not in body and f"agent:{design.id}" not in body

    def test_renaming_the_agent_renames_its_old_mentions(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", color="orange")
        add_comment.execute(
            workspace_id, task_id, f"@[Design](agent:{design.id})", actor=a_person()
        )
        client.force_login(person)
        client.post(
            f"/agents/{design.id}/edit/", {"name": "Designer", "color": "orange"}, headers=HTMX
        )

        [body] = _comment_bodies(_timeline_html(modal(client, task_id)))

        assert _chip("agent", "Designer", " mention-c-orange") in body

    def test_the_description_shows_chips_and_marks_the_reader(
        self, client: Client, person: User, task_id: int
    ) -> None:
        person.first_name = "Ana"
        person.save()
        _describe(person, task_id, f"- [ ] @[me](person:{person.id}) reviews")
        client.force_login(person)

        body = _description_body(modal(client, task_id))

        assert _chip("person", "Ana", " mention-me") in body
        assert 'data-index="0"' in body
        assert f'data-text="@[me](person:{person.id}) reviews"' in body

    def test_an_archived_agent_and_a_ref_to_nobody_stay_readable(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        old = AgentFactory.create(workspace_id=workspace_id, name="Old bot", color="blue")
        leaver = MembershipFactory.create(workspace_id=workspace_id)
        # Both were mentionable when the comment was posted (K115.2).
        add_comment.execute(
            workspace_id,
            task_id,
            f"@[Old bot](agent:{old.id}) and @[Gone](person:{leaver.user_id})",
            actor=a_person(),
        )
        archive_agent.execute(workspace_id, old.id, actor=Actor.person(person.id))
        leaver.delete()
        client.force_login(person)

        [body] = _comment_bodies(_timeline_html(modal(client, task_id)))

        assert _chip("agent", "Old bot", " mention-c-blue mention-archived") in body
        assert '<span class="mention-note">(archived)</span>' in body
        assert "and @Gone</p>" in body
        assert f"person:{leaver.user_id}" not in body

    def test_posting_a_comment_answers_with_the_chip(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", color="orange")
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/comments/", {"text": f"@[x](agent:{design.id})"}, headers=HTMX
        )

        assert response.status_code == 200
        assert _chip("agent", "Design", " mention-c-orange") in response.content.decode()

    def test_saving_the_description_answers_with_the_chip(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", color="orange")
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/edit/", {"description": f"@[x](agent:{design.id})"}, headers=HTMX
        )

        assert response.status_code == 200
        body = _description_body(response.content.decode())
        assert _chip("agent", "Design", " mention-c-orange") in body

    @pytest.mark.parametrize(
        ("path", "field"),
        [("column", "column_id"), ("assignees", "assignee"), ("archive", None)],
        ids=["move-to", "assign", "archive"],
    )
    def test_every_answer_that_redraws_the_timeline_shows_chips(
        self,
        client: Client,
        person: User,
        board_id: int,
        task_id: int,
        path: str,
        field: str | None,
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", color="orange")
        add_comment.execute(workspace_id, task_id, f"@[x](agent:{design.id})", actor=a_person())
        values = {
            "column_id": str(list_columns.execute(workspace_id, board_id)[1].id),
            "assignee": f"person:{person.id}",
        }
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/{path}/", {field: values[field]} if field else {}, headers=HTMX
        )

        assert response.status_code == 200
        timeline = _timeline_html(response.content.decode())
        assert _chip("agent", "Design", " mention-c-orange") in timeline

    def test_the_board_deep_link_shows_chips(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", color="orange")
        add_comment.execute(workspace_id, task_id, f"@[x](agent:{design.id})", actor=a_person())
        client.force_login(person)

        response = client.get(card_page(task_id))

        assert _chip("agent", "Design", " mention-c-orange") in response.content.decode()

    def test_mcp_reads_the_raw_text(self, person: User, task_id: int) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design")
        raw = f"Ask @[Design](agent:{design.id}) and `@[x](agent:1)`"
        add_comment.execute(workspace_id, task_id, raw, actor=a_person())
        _describe(person, task_id, raw)
        agent = FakeAgent(workspace_id=workspace_id)

        task = get_task_tool.TOOL.handler(agent, {"task_id": task_id})["task"]
        activity = list_activity_tool.TOOL.handler(agent, {"task_id": task_id})["activity"]

        assert task["description"] == raw
        assert activity[-2]["text"] == raw


def _mentioned_lines(timeline: str) -> list[str]:
    """The "Mentioned:" line of each timeline item that has one."""
    return re.findall(r'<div class="tl-mentioned">(.*?)</div></div>', timeline, flags=re.DOTALL)


@pytest.mark.integration
@pytest.mark.django_db
class TestMentionValidation:
    """K115.2: a mention of someone who cannot be mentioned is refused in
    the field; a valid one is recorded and listed under its entry."""

    def test_a_refused_mention_in_a_comment_comes_back_in_the_box(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stranger = AgentFactory.create(board=BoardFactory.create())
        typed = f"cc @[Stranger](agent:{stranger.id})"
        client.force_login(person)

        response = client.post(f"/t/{task_id}/comments/", {"text": typed}, headers=HTMX)

        assert response.status_code == 422
        form = _comment_form(response.content.decode())
        assert 'aria-invalid="true"' in form
        assert f">{typed}</textarea>" in form
        assert re.search(rf'<p id="comment-error"[^>]*>Cannot mention agent:{stranger.id}: ', form)
        kinds = [e.kind for e in list_activity.execute(person.membership.workspace_id, task_id)]
        assert kinds == ["created"]

    def test_a_mention_of_someone_who_does_not_open_the_board_is_refused(
        self, client: Client
    ) -> None:
        # K412: the same refusal as a stranger's, for a person of the
        # workspace who does not open the private board.
        owner = MembershipFactory.create(role=Role.OWNER).user
        workspace = owner.membership.workspace
        board = BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE)
        task = TaskFactory.create(column__board=board)
        outsider = MembershipFactory.create(workspace=workspace).user
        client.force_login(owner)

        response = client.post(
            f"/t/{task.id}/comments/",
            {"text": f"cc @[Them](person:{outsider.id})"},
            headers=HTMX,
        )

        assert response.status_code == 422
        form = _comment_form(response.content.decode())
        assert re.search(rf'<p id="comment-error"[^>]*>Cannot mention person:{outsider.id}: ', form)
        assert [e.kind for e in list_activity.execute(workspace.id, task.id)] == []

    def test_a_refused_mention_in_the_description_comes_back_in_edit_mode(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stranger = AgentFactory.create(board=BoardFactory.create())
        typed = f"For @[Stranger](agent:{stranger.id})"
        client.force_login(person)

        response = client.post(f"/t/{task_id}/edit/", {"description": typed}, headers=HTMX)

        assert response.status_code == 422
        html = response.content.decode()
        form = re.search(r'<form [^>]*data-inline-edit="description"[^>]*>', html)
        assert form and " hidden" not in form.group(0)
        read = re.search(r"<div data-read[^>]*>", html)
        assert read and re.search(r"\shidden[\s>]", read.group(0))
        textarea = re.search(
            r'<textarea id="task-description-input"([^>]*)>\n(.*?)</textarea>', html, re.DOTALL
        )
        assert textarea is not None
        assert 'aria-invalid="true"' in textarea.group(1)
        assert (
            'aria-describedby="task-description-error task-description-draft-hint '
            'task-description-keys"' in textarea.group(1)
        )
        assert textarea.group(2) == typed
        assert re.search(
            rf'id="task-description-error"[^>]*role="alert">Cannot mention agent:{stranger.id}: ',
            html,
        )
        assert _stored(person, task_id)[1] == ""

    def test_a_comment_lists_who_it_mentioned(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", color="orange")
        client.force_login(person)

        response = client.post(
            f"/t/{task_id}/comments/", {"text": f"cc @[x](agent:{design.id})"}, headers=HTMX
        )

        assert response.status_code == 200
        [line] = _mentioned_lines(_timeline_html(response.content.decode()))
        assert line.startswith("<span>Mentioned:</span>")
        assert _chip("agent", "Design", " mention-c-orange") in line

    def test_a_description_edit_lists_only_who_it_added(
        self, client: Client, person: User, task_id: int
    ) -> None:
        person.first_name = "Ana"
        person.save()
        workspace_id = person.membership.workspace_id
        design = AgentFactory.create(workspace_id=workspace_id, name="Design", color="orange")
        _describe(person, task_id, f"@[x](agent:{design.id}) builds")
        _describe(person, task_id, f"@[x](agent:{design.id}) builds, @[me](person:{person.id})")
        client.force_login(person)

        lines = _mentioned_lines(_timeline_html(modal(client, task_id)))

        assert len(lines) == 2
        assert _chip("agent", "Design", " mention-c-orange") in lines[0]
        assert _chip("person", "Ana", " mention-me") in lines[1]
        assert "Design" not in lines[1]


def _quote_origins(html: str) -> dict[str, str]:
    """K392: each quote source of the page by id, with its origin line."""
    return {
        found["id"]: unescape(found["origin"])
        for found in re.finditer(
            r'<(?:li|div) [^>]*id="(?P<id>[\w-]+)"[^>]*data-quote-source '
            r'data-quote-origin="(?P<origin>[^"]*)"',
            html,
        )
    }


def _tag(html: str, marker: str) -> str:
    """The opening tag that carries `marker`."""
    match = re.search(rf"<[a-z]+ [^>]*{marker}[^>]*>", html)
    assert match is not None, f"no tag with {marker}"
    return match.group(0)


@pytest.mark.integration
@pytest.mark.django_db
class TestQuoteSources:
    """K392: what tasks/quote.js quotes from. The description and every
    comment, request and answer bubble are sources, each with the origin
    line its quote goes in under, the bubbles' linking to their entry; event
    lines are not. The description and the activity are one Tab stop each
    for quoting from the keyboard, with their keys as the description."""

    def test_the_description_is_a_source_and_a_region_of_blocks(
        self, client: Client, person: User, task_id: int
    ) -> None:
        update_task.execute(
            person.membership.workspace_id,
            task_id,
            TaskEdit(description="Ship it.\n\n- Cap at 5000 rows."),
            actor=Actor.person(person.id),
        )
        client.force_login(person)

        html = modal(client, task_id)

        assert _quote_origins(_description_field(html)) == {
            "task-description-body": "In the description:"
        }
        body = _tag(html, 'id="task-description-body"')
        for attribute in (
            'data-quote-region="blocks"',
            'tabindex="0"',
            'role="region"',
            'aria-label="Description text"',
            'aria-describedby="task-description-quote-keys"',
        ):
            assert attribute in body
        assert 'id="task-description-quote-keys"' in _description_field(html)

    def test_an_empty_description_quotes_nothing(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        field = _description_field(modal(client, task_id))

        assert "data-quote-source" not in field
        assert "task-description-quote-keys" not in field

    def test_each_bubble_links_its_origin_to_its_entry_and_events_have_none(
        self, client: Client, person: User, task_id: int
    ) -> None:
        workspace_id = person.membership.workspace_id
        coder = AgentFactory.create(workspace_id=workspace_id, name="Code [beta]")
        add_comment.execute(workspace_id, task_id, "Draft is up", actor=Actor.agent(coder.id))
        request_id = _ask(person, task_id, "Ship?", "e1")
        answer_approval.execute(Actor.person(person.id), workspace_id, request_id, True, "Go")
        activity = list_activity.execute(workspace_id, task_id)
        entries = {str(e.kind): e.id for e in activity}
        name = activity[-1].author.name
        client.force_login(person)

        timeline = _timeline_html(modal(client, task_id))

        link = f"/t/{task_id}/#entry-"
        assert _quote_origins(timeline) == {
            f"entry-{entries['comment']}": (
                f"In [Code \\[beta\\]'s comment]({link}{entries['comment']}):"
            ),
            f"entry-{entries['approval_requested']}": (
                f"In [SDR e1's request]({link}{entries['approval_requested']}):"
            ),
            f"entry-{entries['approved']}": f"In [{name}'s answer]({link}{entries['approved']}):",
        }
        assert "data-quote-source" not in _bubble(timeline, "created")

    def test_the_activity_is_one_region_of_entries_around_the_timeline(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        html = modal(client, task_id)

        region = re.search(
            r'<div data-quote-region="entries" tabindex="0" role="region" '
            r'aria-label="Activity entries" aria-describedby="task-activity-quote-keys"[^>]*>\s*'
            r'<ol id="task-timeline"',
            html,
        )
        assert region is not None
        assert 'id="task-activity-quote-keys"' in html

    def test_a_posted_comment_comes_back_as_a_source(
        self, client: Client, person: User, task_id: int
    ) -> None:
        client.force_login(person)

        response = client.post(f"/t/{task_id}/comments/", {"text": "Hi"}, headers=HTMX)

        entry = list_activity.execute(person.membership.workspace_id, task_id)[-1]
        name = entry.author.name
        assert _quote_origins(_timeline_html(response.content.decode())) == {
            f"entry-{entry.id}": f"In [{name}'s comment](/t/{task_id}/#entry-{entry.id}):"
        }

    def test_the_waiting_question_quotes_into_its_reply_note(
        self, client: Client, person: User, task_id: int
    ) -> None:
        """K392.2 (the owner on request 435): under the request's entry, into
        #answer-text rather than the comment box."""
        _ask(person, task_id, "Ship?", "e1")
        [asked] = [
            e
            for e in list_activity.execute(person.membership.workspace_id, task_id)
            if e.kind == "approval_requested"
        ]
        client.force_login(person)

        html = modal(client, task_id)

        [box] = _wait_boxes(html)
        assert _quote_origins(box) == {
            "task-wait-question": f"In [SDR e1's request](/t/{task_id}/#entry-{asked.id}):"
        }
        question = _tag(box, 'id="task-wait-question"')
        for attribute in (
            'data-quote-target="#answer-text"',
            'data-quote-region="blocks"',
            'tabindex="0"',
            'role="region"',
            'aria-label="Request text"',
            'aria-describedby="task-wait-quote-keys"',
        ):
            assert attribute in question
        assert 'id="task-wait-quote-keys"' in box
        assert '<textarea id="answer-text"' in box

    def test_the_cards_waiting_question_on_the_board_is_not_a_source(
        self, client: Client, person: User, board_id: int, task_id: int
    ) -> None:
        _ask(person, task_id, "Ship?", "e1")
        client.force_login(person)

        [box] = _wait_boxes(client.get(board_page(board_id)).content.decode())

        assert "data-quote-source" not in box
