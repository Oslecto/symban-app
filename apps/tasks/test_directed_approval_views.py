"""K413.2: a request an agent asked of one person, as the board, the task
modal and the top-bar counter show it to that person and to the others
(Design D1-D4, approval 506)."""

import re
from dataclasses import dataclass

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._page_helpers import board_page
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns, set_board_visibility
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task, request_approval
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

HTMX = {"HX-Request": "true"}


@dataclass(frozen=True)
class Scene:
    """Rita (owner) and Ana Souza share the board Sales; the agent Dev
    asked Ana on the task "Swap the email provider"."""

    rita: User
    ana: User
    workspace_id: int
    board_id: int
    task_id: int
    request_id: int


@pytest.fixture
def scene(db: None) -> Scene:
    workspace_id = WorkspaceFactory.create().id
    rita = MembershipFactory.create(
        workspace_id=workspace_id, role=Role.OWNER, user__first_name="Rita"
    ).user
    ana = MembershipFactory.create(
        workspace_id=workspace_id, user__first_name="Ana", user__last_name="Souza"
    ).user
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    dev = AgentFactory.create(board=board, name="Dev")
    column = list_columns.execute(workspace_id, board.id)[0].id
    task = create_task.execute(
        workspace_id, column, TaskData(title="Swap the email provider"), actor=Actor.agent(dev.pk)
    )
    request = request_approval.execute(
        Actor.agent(dev.pk), workspace_id, task.id, "Switch to B?", None, "e1", to_person_id=ana.pk
    )
    return Scene(rita, ana, workspace_id, board.id, task.id, request.pk)


def _board(client: Client, scene: Scene, person: User) -> str:
    client.force_login(person)
    return client.get(board_page(scene.board_id)).content.decode()


def _card(html: str, task_id: int) -> str:
    match = re.search(rf'<article [^>]*data-task="{task_id}".*?</article>', html, re.S)
    assert match is not None
    return match.group(0)


def _modal(client: Client, scene: Scene, person: User) -> str:
    client.force_login(person)
    return client.get(f"/t/{scene.task_id}/", headers=HTMX).content.decode()


def _text(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def _timeline(html: str) -> str:
    match = re.search(r'<ol id="task-timeline".*?</ol>', html, re.S)
    assert match is not None
    return match.group(0)


def _pill(html: str) -> str:
    match = re.search(r'<span id="waiting-pill".*?</span>\s*</summary>', html, re.S)
    assert match is not None
    return match.group(0)


@pytest.mark.integration
@pytest.mark.django_db
class TestForThePersonAsked:
    def test_the_card_is_amber_with_asked_you_and_the_answer(
        self, client: Client, scene: Scene
    ) -> None:
        card = _card(_board(client, scene, scene.ana), scene.task_id)

        assert "border-wait-border bg-[linear-gradient" in card
        assert "data-wait-other" not in card
        assert "Waiting on you AS Asked you" in _text(card)
        assert 'value="approve"' in card

    def test_the_counter_counts_it(self, client: Client, scene: Scene) -> None:
        pill = _pill(_board(client, scene, scene.ana))

        assert 'data-here="1"' in pill


@pytest.mark.integration
@pytest.mark.django_db
class TestForSomeoneElse:
    def test_the_card_is_gray_waiting_on_ana_with_details_only(
        self, client: Client, scene: Scene
    ) -> None:
        card = _card(_board(client, scene, scene.rita), scene.task_id)

        assert "bg-[linear-gradient" not in card
        assert "data-wait-other" in card
        assert 'aria-label="Waiting on Ana Souza"' in card
        assert "Waiting on Ana AS Ana Souza" in _text(card)
        assert 'value="approve"' not in card
        assert "Details" in _text(card)

    def test_the_counter_leaves_it_out_and_lists_it_under_asked_others(
        self, client: Client, scene: Scene
    ) -> None:
        html = _board(client, scene, scene.rita)

        assert 'data-here="0"' in _pill(html)
        others = html.split('id="waiting-asked-others"', 1)[1].split("</ul>", 1)[0]
        assert "Asked others 1" in _text('<p id="waiting-asked-others"' + others)
        assert "Asked Ana Souza" in _text(others)

    def test_the_modal_puts_the_answer_behind_answer_for_ana(
        self, client: Client, scene: Scene
    ) -> None:
        html = _modal(client, scene, scene.rita)
        details = html.split("<details", 1)[1].split("</details>", 1)[0]

        assert "data-answer-for" in details
        assert "Answer for Ana" in _text(details)
        assert 'name="action" value="approve"' in details

    def test_an_answer_from_the_modal_reads_approved_for_ana(
        self, client: Client, scene: Scene
    ) -> None:
        client.force_login(scene.rita)
        client.post(
            f"/approvals/{scene.request_id}/answer/",
            {"action": "approve", "text": ""},
            headers={**HTMX, "HX-Target": "task-wait-slot"},
        )

        assert "approved for Ana" in _text(_timeline(_modal(client, scene, scene.rita)))


@pytest.mark.integration
@pytest.mark.django_db
class TestTimeline:
    def test_names_the_person_asked(self, client: Client, scene: Scene) -> None:
        timeline = _text(_timeline(_modal(client, scene, scene.rita)))

        assert "Dev Agent asked Ana Souza" in timeline
        assert "Waiting on Ana" in timeline


@pytest.mark.integration
@pytest.mark.django_db
class TestOnceThePersonCannotAnswer:
    def test_it_is_for_anyone_with_a_note(self, client: Client, scene: Scene) -> None:
        # Private: the owner, an owner, still opens it; Ana no longer does.
        set_board_visibility.execute(
            scene.workspace_id,
            scene.board_id,
            BoardVisibility.PRIVATE,
            actor=Actor.person(scene.rita.pk),
        )

        card = _card(_board(client, scene, scene.rita), scene.task_id)

        assert "data-wait-other" not in card
        assert "bg-[linear-gradient" in card
        assert "Asked Ana Souza, who no longer opens this board." in _text(card)
