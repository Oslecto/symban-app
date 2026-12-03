"""The send shortcut in a real browser (K362, option A on request 368):
Cmd+Enter on a Mac, Ctrl+Enter elsewhere, posts or saves in the five
multi-line boxes, and each hint names the key of the platform. Enter and
Shift+Enter stay line breaks. The rules (which platform is Apple, which keys
send) are proved in core/static/js/send_keys.test.js.

The platform is what the page's script reads (navigator.userAgentData and
navigator.platform), set before any script runs. Firefox's own Ctrl+Enter
menu on a Mac cannot be reproduced in Chromium: what fixes it is the hint
saying ⌘."""

import re
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.agents.domain.actors import Actor
from apps.boards.domain.card_fields import FieldInput
from apps.tasks._e2e_helpers import SignedInBoard, a_signed_in_board
from apps.tasks.usecases import get_approval_request, request_approval

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

MAC = {"agent": "macOS", "platform": "MacIntel", "keys": "Meta+Enter", "hint": "⌘ Enter"}
WINDOWS = {"agent": "Windows", "platform": "Win32", "keys": "Control+Enter", "hint": "Ctrl+Enter"}


def _on(page: Page, system: dict[str, str]) -> dict[str, str]:
    page.add_init_script(
        f"""
        Object.defineProperty(Navigator.prototype, "userAgentData", {{
          get: () => ({{ platform: "{system["agent"]}" }}),
        }});
        Object.defineProperty(Navigator.prototype, "platform", {{
          get: () => "{system["platform"]}",
        }});
        """
    )
    return system


def _open_card(page: Page, task_id: int) -> None:
    page.goto(f"/t/{task_id}/")
    expect(page.locator("#task-modal-title")).to_be_visible()


@pytest.mark.parametrize("system", [MAC, WINDOWS], ids=["mac", "windows"])
def test_the_comment_posts_with_the_platform_key_and_clears_its_draft(
    page: Page, sign_in: Callable[[User], None], system: dict[str, str]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Review the plan")
    _on(page, system)
    _open_card(page, task_id)

    expect(page.locator("#comment-keys")).to_have_text(
        f"{system['hint']} to post · line breaks are kept"
    )
    box = page.get_by_label("Write a comment or update")
    box.fill("First line")
    box.press("Shift+Enter")
    box.press("Enter")
    box.press_sequentially("Third line")
    expect(box).to_have_value("First line\n\nThird line")
    expect(page.locator("#comment-form [data-draft-hint]")).to_contain_text("Draft saved")

    box.press(system["keys"])
    expect(page.locator("#task-timeline")).to_contain_text("Third line")
    expect(page.get_by_label("Write a comment or update")).to_have_value("")
    page.reload()
    expect(page.get_by_label("Write a comment or update")).to_have_value("")
    expect(page.locator("#comment-form [data-draft-hint]")).to_be_hidden()


def test_enter_picks_a_mention_and_the_send_key_then_posts(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in, agent="Coder")
    task_id = board.task("Review the plan")
    system = _on(page, MAC)
    _open_card(page, task_id)

    box = page.get_by_label("Write a comment or update")
    box.press_sequentially("Ask @Cod")
    listbox = page.get_by_role("listbox", name="People and agents to mention")
    expect(listbox.get_by_role("option")).to_have_text([re.compile(r"Coder\s*Agent$")])
    box.press("Enter")
    expect(box).to_have_value(f"Ask @[Coder](agent:{board.agent_id}) ")
    expect(page.locator("#task-timeline")).not_to_contain_text("Ask")

    box.press(system["keys"])
    expect(page.locator("#task-timeline")).to_contain_text("Mentioned:Coder")
    expect(page.get_by_label("Write a comment or update")).to_have_value("")


def test_the_description_saves_with_the_key(page: Page, sign_in: Callable[[User], None]) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Review the plan")
    system = _on(page, MAC)
    _open_card(page, task_id)

    description = page.locator("#task-description-field")
    description.get_by_role("button", name="Edit description").click()
    expect(page.locator("#task-description-keys")).to_have_text(
        "Markdown · ⌘ Enter to save · Esc cancels and discards the draft"
    )
    box = page.locator("#task-description-input")
    box.fill("For the launch")
    box.press("Shift+Enter")
    box.press_sequentially("on Monday.")
    expect(description.locator("[data-draft-hint]")).to_contain_text("Draft saved")
    box.press(system["keys"])
    expect(page.locator("#task-description-body")).to_have_text("For the launch\non Monday.")
    # Saved by key like Save: the K359.2 draft is gone, nothing to restore.
    page.reload()
    expect(page.locator("#task-description-body")).to_have_text("For the launch\non Monday.")
    expect(description.locator("[data-draft-hint]")).to_be_hidden()
    expect(description.locator("[data-draft-notice]")).to_be_hidden()


def test_a_long_text_field_saves_with_the_key(page: Page, sign_in: Callable[[User], None]) -> None:
    board = a_signed_in_board(sign_in, fields=(FieldInput(name="Notes", type="long_text"),))
    task_id = board.task("Review the plan")
    system = _on(page, WINDOWS)
    _open_card(page, task_id)

    field = page.locator("[data-card-field]", has=page.get_by_text("Notes", exact=True))
    field.get_by_role("button", name="Edit Notes").click()
    expect(field.locator("[data-saving-label]")).to_have_text("Ctrl+Enter to save · Esc to cancel")
    box = field.get_by_role("textbox")
    box.fill("Check the logs")
    box.press(system["keys"])
    expect(field.locator("[data-field-read]")).to_have_text("Check the logs")
    expect(box).to_be_hidden()


def test_the_playbook_saves_with_the_key(page: Page, sign_in: Callable[[User], None]) -> None:
    board = a_signed_in_board(sign_in)
    system = _on(page, MAC)
    page.goto(f"/b/{board.board_id}/settings/playbook/edit/")

    expect(page.locator("#doc-keys")).to_have_text("Markdown · ⌘ Enter to save")
    box = page.get_by_role("textbox")
    box.fill("# Rules\n\nShip small.")
    box.press(system["keys"])
    expect(page).to_have_url(re.compile(rf"/b/{board.board_id}/settings/playbook/$"))
    expect(page.get_by_text("Ship small.")).to_be_visible()


def _asks(board: SignedInBoard, options: tuple[str, ...] | None = None) -> tuple[int, int]:
    task_id = board.task("Send the newsletter")
    request = request_approval.execute(
        Actor.agent(board.agent_id),
        board.workspace_id,
        task_id,
        "Send the newsletter to 3,000 people?",
        "Send",
        f"e2e-ask-{task_id}",
        options=options,
    )
    return task_id, request.id


def test_the_approval_answer_approves_with_the_key_and_its_note(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id, request_id = _asks(board)
    system = _on(page, WINDOWS)
    _open_card(page, task_id)

    wait = page.locator("#task-wait-slot")
    expect(wait.locator("[data-answer-keys]")).to_have_text("Ctrl+Enter to approve")
    box = wait.get_by_label("Your reply (optional)")
    box.fill("Go ahead")
    box.press(system["keys"])
    expect(page.locator("#task-modal-status")).to_have_text("Approved.")
    expect(wait.locator("[data-waitbox]")).to_have_count(0)

    request = get_approval_request.execute(board.workspace_id, request_id)
    assert (request.state, request.answer) == ("approved", "Go ahead")


def test_the_approval_answer_sends_the_checked_choice_with_the_key(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id, request_id = _asks(board, options=("Today", "Monday"))
    system = _on(page, MAC)
    _open_card(page, task_id)

    wait = page.locator("#task-wait-slot")
    expect(wait.locator("[data-answer-keys]")).to_have_text("⌘ Enter to send your choice")
    wait.get_by_role("radio", name=re.compile("Monday")).check()
    box = wait.get_by_label("Note (optional)")
    box.fill("After the review")
    box.press(system["keys"])
    expect(wait.locator("[data-waitbox]")).to_have_count(0)

    request = get_approval_request.execute(board.workspace_id, request_id)
    assert (request.state, request.choices, request.answer) == (
        "approved",
        ("B",),
        "After the review",
    )
