"""Syntax highlight in a real browser (K365): a card's description with a
```python and a ```diff block shows the code coloured by token and each
diff line tinted edge to edge, and at 360px the block scrolls inside its own
box with the tint following the scroll, never the page."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import a_signed_in_board
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

LONG = "PoliticaDeRetry.PipelineDaRequisicao.ExecuteAsync(async _ => await requisicao.Get())"
DESCRIPTION = f"""```python
def ship(task):  # done
    return "ok"
```

```diff
@@ -1,2 +1,2 @@
-            var resposta = {LONG};
+            var resposta = await {LONG};
             statusCode = resposta.StatusCode;
```
"""


def test_colours_the_code_and_tints_each_diff_line_across_the_scroll(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = create_task.execute(
        board.workspace_id,
        board.column_id("To do"),
        TaskData(title="Fix retry", description=DESCRIPTION),
        actor=Actor.person(board.user.id),
    ).id
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")

    keyword = card.locator(".hl-k", has_text="def")
    expect(keyword).to_be_visible()
    code_color = keyword.evaluate("k => getComputedStyle(k.closest('pre')).color")
    expect(keyword).not_to_have_css("color", code_color)
    expect(card.locator(".hl-c")).to_have_css("font-style", "italic")
    expect(card.locator("pre").first).to_have_text('def ship(task):  # done\n    return "ok"\n')

    added = card.locator(".hl-add")
    expect(added).to_have_count(1)
    expect(added).not_to_have_css("background-color", "rgba(0, 0, 0, 0)")
    diff = card.locator("pre").nth(1)
    diff.evaluate("pre => { pre.scrollLeft = pre.scrollWidth }")
    widths = diff.evaluate(
        """pre => ({
            line: pre.querySelector('.hl-add').getBoundingClientRect().width,
            scroll: pre.scrollWidth,
            client: pre.clientWidth,
            page: [document.documentElement.scrollWidth, document.documentElement.clientWidth],
        })"""
    )
    # The tinted line is as wide as everything the block scrolls through.
    assert abs(widths["line"] - widths["scroll"]) <= 1
    # At 360px (no both_widths: the tint, not a width's layout, is under test).
    assert widths["scroll"] > widths["client"], "the long line should scroll inside the block"
    assert widths["page"][0] <= widths["page"][1], "the page scrolls sideways"
