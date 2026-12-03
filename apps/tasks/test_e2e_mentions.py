"""The @ autocomplete in a real browser (K352): people and agents in one
list, without group headings, ranked by how the name matches what was
typed, so "@co" + Enter mentions the agent whose name starts with "co"
before a person whose name only holds it. The ranking rules themselves are
proved in mentions.test.js."""

import re
from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.tasks._e2e_helpers import a_signed_in_board
from apps.workspaces.factories import MembershipFactory, UserFactory

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]


def test_at_co_and_enter_mentions_the_name_that_starts_with_co(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    # A person "Maycon" holds "co", the agent "Coordenador" starts with it
    # (the case the owner hit).
    board = a_signed_in_board(sign_in, agent="Coordenador")
    MembershipFactory.create(
        workspace_id=board.workspace_id, user=UserFactory.create(first_name="Maycon")
    )
    page.goto(f"/t/{board.task('Plan the sprint')}/")
    comment = page.get_by_label("Write a comment or update")

    comment.press_sequentially("@co")

    listbox = page.get_by_role("listbox", name="People and agents to mention")
    # Each option reads avatar, name and tag ("CCoordenadorAgent").
    expect(listbox.get_by_role("option")).to_have_text(
        [re.compile(r"Coordenador\s*Agent$"), re.compile(r"Maycon\s*Person$")]
    )
    expect(listbox).not_to_contain_text("People")
    expect(listbox).not_to_contain_text("Agents on this board")
    comment.press("Enter")
    expect(comment).to_have_value(f"@[Coordenador](agent:{board.agent_id}) ")
