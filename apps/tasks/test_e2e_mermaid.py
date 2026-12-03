"""Mermaid diagrams in a real browser (K356): a ```mermaid block of a .md
attachment or of a card's description is drawn as an SVG, scrolls inside
its own box at 360px, follows the theme, and a block that cannot be drawn
keeps its code under a short note.

The library is never fetched from the CDN here: its pinned npm package is
downloaded once (checked against the registry's sha512) into a cache outside
the repository, and every request for it is answered from there."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, Route, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import MERMAID, a_signed_in_board, serve_mermaid
from apps.tasks.domain.attachments import UI_MAX_BYTES
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_attachment, create_task

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

DIAGRAMS = """# Plan

```mermaid
flowchart TD
  subgraph Web
    A[Start] --> B{Ready?}
  end
  B -->|yes| C[Ship]
```

```mermaid
graph LR
  A --> B --> C --> D --> E --> F --> G --> H --> I --> J --> K --> L
```

```mermaid
sequenceDiagram
  Person->>Agent: Dispatch
  Agent-->>Person: Done
```

```mermaid
classDiagram
  class Task { +title }
  Task --> Column
```

```mermaid
stateDiagram-v2
  [*] --> Todo
  Todo --> Done
```

```mermaid
erDiagram
  BOARD ||--o{ TASK : has
```

```mermaid
gantt
  dateFormat YYYY-MM-DD
  section Build
  Code :a1, 2026-11-01, 3d
```

```mermaid
flowchart TD
  X["<img src=x onerror=window.pwned=1>"] --> Y[<script>window.pwned=2</script>]
  click X href "javascript:window.pwned=3"
```

```mermaid
this is not a diagram
```
"""
DRAWABLE = 8


def _page_fits(page: Page) -> None:
    sizes = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert sizes[0] <= sizes[1], "the page scrolls sideways"


@pytest.mark.both_widths
def test_draws_each_diagram_of_an_md_attachment(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    serve_mermaid(page)
    board = a_signed_in_board(sign_in)
    task_id = board.task("Read the spec")
    add_attachment.execute(
        board.workspace_id,
        task_id,
        "spec.md",
        DIAGRAMS.encode(),
        limit=UI_MAX_BYTES,
        actor=Actor.person(board.user.id),
    )
    page.goto(f"/t/{task_id}/")
    page.locator("#attachments").get_by_role("link", name="spec.md").click()
    # Beside the card (K360.1): a region of the card's dialog.
    viewer = page.locator("#task-modal").get_by_role("region", name="spec.md")

    figures = viewer.get_by_role("region", name="Diagram")
    expect(figures).to_have_count(DRAWABLE)
    expect(figures.locator("svg")).to_have_count(DRAWABLE)
    expect(figures.nth(0)).to_contain_text("Ship")
    expect(viewer.get_by_text("Couldn't draw this diagram.", exact=True)).to_be_visible()
    expect(viewer.locator("pre.md-mermaid")).to_have_text("this is not a diagram\n")
    # Nothing of the text ran or became an element.
    assert page.evaluate("() => window.pwned") is None
    # An <img> of the app itself may stay (K361: labels are HTML), never its handler.
    expect(figures.locator("script, [onerror], a[href^='javascript']")).to_have_count(0)
    # The long chain keeps its size and scrolls inside its box.
    chain = figures.nth(1)
    width = page.viewport_size["width"] if page.viewport_size else 0
    if width < 640:
        assert chain.evaluate("box => box.scrollWidth > box.clientWidth")
    _page_fits(page)


def test_draws_the_description_and_follows_the_theme(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    serve_mermaid(page)
    board = a_signed_in_board(sign_in)
    task_id = create_task.execute(
        board.workspace_id,
        board.column_id("To do"),
        TaskData(title="Plan", description="```mermaid\ngraph TD\n  A[Start] --> B[Ship]\n```"),
        actor=Actor.person(board.user.id),
    ).id
    page.emulate_media(color_scheme="light")
    page.goto(f"/t/{task_id}/")

    figure = page.locator("#task-modal").get_by_role("region", name="Diagram")
    expect(figure.locator("svg")).to_have_count(1)
    node = figure.locator(".node rect").first
    light = node.evaluate("rect => getComputedStyle(rect).fill")

    page.evaluate("() => window.setTheme('dark')")

    expect(node).not_to_have_css("fill", light)
    _page_fits(page)


def test_shows_the_code_when_the_library_does_not_load(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    page.route(f"https://unpkg.com/{MERMAID}/**", lambda route: route.abort())
    board = a_signed_in_board(sign_in)
    task_id = create_task.execute(
        board.workspace_id,
        board.column_id("To do"),
        TaskData(title="Plan", description="```mermaid\ngraph TD\n  A --> B\n```"),
        actor=Actor.person(board.user.id),
    ).id

    with page.expect_event("requestfailed", lambda request: MERMAID in request.url):
        page.goto(f"/t/{task_id}/")

    card = page.locator("#task-modal")
    # The block is back to idle once the failed import is handled.
    expect(card.locator("pre.md-mermaid:not([data-mermaid])")).to_have_text("graph TD\n  A --> B\n")
    expect(card.get_by_role("region", name="Diagram")).to_have_count(0)


# K356 review: a `%%{init}%%` directive in the diagram text must not loosen
# the security level, nor bring CSS or an image that loads from elsewhere.
# Since K361 labels are HTML anyway, and the page's img-src stops the rest.
DIRECTIVES = """```mermaid
%%{init: {"flowchart": {"htmlLabels": true}}}%%
flowchart TD
  A["<img src=https://track.invalid/a.png>"] --> B
```

```mermaid
%%{init: {"htmlLabels": true, "flowchart": {"htmlLabels": true}}}%%
flowchart TD
  A["<img src=https://track.invalid/b.png>"] --> B
```

```mermaid
%%{init: {"securityLevel": "loose", "flowchart": {"htmlLabels": true}}}%%
flowchart TD
  A["<img src=x onerror=window.pwned=1>"] --> B
```

```mermaid
%%{init: {"themeCSS": ".node rect { fill: url(https://track.invalid/c.png) }"}}%%
flowchart TD
  A --> B
```
"""


def test_a_directive_cannot_load_anything_from_elsewhere(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    serve_mermaid(page)
    tracked: list[str] = []

    def track(route: Route) -> None:
        tracked.append(route.request.url)
        route.fulfill(status=204)

    page.route("https://track.invalid/**", track)
    board = a_signed_in_board(sign_in)
    task_id = create_task.execute(
        board.workspace_id,
        board.column_id("To do"),
        TaskData(title="Plan", description=DIRECTIVES),
        actor=Actor.person(board.user.id),
    ).id

    page.goto(f"/t/{task_id}/")

    figures = page.locator("#task-modal").get_by_role("region", name="Diagram")
    expect(figures.locator("svg")).to_have_count(4)
    page.wait_for_load_state("networkidle")
    assert tracked == []
    expect(figures.locator("script, [onerror]")).to_have_count(0)
    assert page.evaluate("() => window.pwned") is None


# K361: the three diagrams of the plan.md the owner reported, as he wrote them.
# Labels that start with "1. " (read as a Markdown list and dropped with SVG
# labels), long labels that must wrap, `{}` and accents in a label, a
# self-transition and `[*]`.
PLAN = """# Plan

```mermaid
flowchart TD
    A["1. Sincronização configuracoes/ (exists)"] --> B["2. ConfiguracoesGateway (exists)"]
    G["IMultiplosEstoquesService.EstaHabilitado (exists)"] --> C
    B --> C["3. Serviço da regra do estoque único (new, AD-007)"]
    C --> D["4. CatalogoProdutosViewModelCore (exists)"]
    D --> E["5. Catálogo Android e iOS (exists): botão desabilitado"]
    C --> F["6. Edição do item iOS e Android (exists): campo travado + aviso"]
    C --> H["7. Salvar do catálogo, Salvar da edição, Gerar pedido (exists)"]
    H --> I["8. out: diálogo 'Estoques diferentes' ou pedido salvo com um estoque"]
```

```mermaid
erDiagram
    Empresa ||--o{ Configuracoes : "chave NAO_PERMITIR_VENDA_DE_PRODUTOS_DE_ESTOQUES_DIFERENTES_{empresa_id}"
    Pedido ||--o{ ItemPedido : "tem"
    ItemPedido }o--o| Estoque : "estoque_id (nulo = estoque padrão)"
```

```mermaid
stateDiagram-v2
    [*] --> Livre
    Livre --> Travado : primeiro item com quantidade maior que zero (feature habilitada e configuração true)
    Travado --> Travado : novo item ou nova quantidade no estoque travado
    Travado --> Livre : todos os itens zerados ou excluídos
```
"""
FLOWCHART_LABELS = [
    "1. Sincronização configuracoes/ (exists)",
    "2. ConfiguracoesGateway (exists)",
    "IMultiplosEstoquesService.EstaHabilitado (exists)",
    "3. Serviço da regra do estoque único (new, AD-007)",
    "4. CatalogoProdutosViewModelCore (exists)",
    "5. Catálogo Android e iOS (exists): botão desabilitado",
    "6. Edição do item iOS e Android (exists): campo travado + aviso",
    "7. Salvar do catálogo, Salvar da edição, Gerar pedido (exists)",
    "8. out: diálogo 'Estoques diferentes' ou pedido salvo com um estoque",
]
ER_LABELS = [
    "chave NAO_PERMITIR_VENDA_DE_PRODUTOS_DE_ESTOQUES_DIFERENTES_{empresa_id}",
    "tem",
    "estoque_id (nulo = estoque padrão)",
]
STATE_LABELS = [
    "primeiro item com quantidade maior que zero (feature habilitada e configuração true)",
    "novo item ou nova quantidade no estoque travado",
    "todos os itens zerados ou excluídos",
]

# What a figure shows, measured in the page: each node's label text, whether
# that text (the extent of its glyphs, through a Range) sits inside the
# node's largest shape, each edge label's text, and whether two edge labels
# overlap. 1px of slack for subpixel rounding.
MEASURE = """figure => {
  const SLACK = 1;
  const text = (el) => el.textContent.replace(/\\s+/g, " ").trim();
  const glyphs = (el) => { const r = document.createRange(); r.selectNodeContents(el); return r.getBoundingClientRect(); };
  const area = (r) => r.width * r.height;
  const inside = (a, b) => a.left >= b.left - SLACK && a.right <= b.right + SLACK
    && a.top >= b.top - SLACK && a.bottom <= b.bottom + SLACK;
  const overlap = (a, b) => a.left < b.right - SLACK && b.left < a.right - SLACK
    && a.top < b.bottom - SLACK && b.top < a.bottom - SLACK;
  const nodes = [...figure.querySelectorAll("g.node")].map((node) => {
    const label = node.querySelector(".label, .nodeLabel, text");
    const shapes = [...node.querySelectorAll("rect, polygon, path, circle, ellipse")]
      .filter((shape) => !label || !label.contains(shape))
      .map((shape) => shape.getBoundingClientRect())
      .sort((a, b) => area(b) - area(a));
    const words = label ? text(label) : "";
    return {
      text: words,
      inside: !words || (shapes.length > 0 && inside(glyphs(label), shapes[0])),
    };
  });
  const edges = [...figure.querySelectorAll("g.edgeLabel")]
    .filter((label) => text(label))
    .map((label) => ({ text: text(label), box: glyphs(label) }));
  const crossing = edges.some((a, i) => edges.slice(i + 1).some((b) => overlap(a.box, b.box)));
  return { nodes, edges: edges.map((edge) => edge.text), crossing };
}"""


def test_draws_the_reported_plan_with_every_label_in_its_box(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    serve_mermaid(page)
    board = a_signed_in_board(sign_in)
    task_id = create_task.execute(
        board.workspace_id,
        board.column_id("To do"),
        TaskData(title="Plan", description=PLAN),
        actor=Actor.person(board.user.id),
    ).id
    page.goto(f"/t/{task_id}/")
    figures = page.locator("#task-modal").get_by_role("region", name="Diagram")
    expect(figures.locator("svg")).to_have_count(3)
    page.evaluate("() => document.fonts.ready")

    flowchart, er, state = (figures.nth(index).evaluate(MEASURE) for index in range(3))

    assert [node["text"] for node in flowchart["nodes"]] == FLOWCHART_LABELS
    assert sorted(er["edges"]) == sorted(ER_LABELS)
    assert sorted(state["edges"]) == sorted(STATE_LABELS)
    assert {node["text"] for node in state["nodes"]} >= {"Livre", "Travado"}
    for drawn in (flowchart, er, state):
        assert [node["text"] for node in drawn["nodes"] if not node["inside"]] == []
        assert not drawn["crossing"], "two edge labels overlap"
    _page_fits(page)


# K361: labels are HTML again, so what an HTML label could load from
# elsewhere is stopped by the page's policy (img-src 'self' data: blob:)
# before the library even finishes drawing. Each line tries one way out.
ESCAPES = """```mermaid
flowchart TD
  A["<img src=https://track.invalid/img.png> img"] --> B["<div style='background:url(https://track.invalid/style.png)'>style</div>"]
  B --> C["<svg><image href=https://track.invalid/svg.png /></svg> svg"]
  C --> D["`**md** <img src=https://track.invalid/md.png>`"]
  D --> E["<img src=x onerror=window.pwned=4> onerror"]
  E --> F["<script>window.pwned=5</script> script"]
  click F call alert(1)
```

```mermaid
stateDiagram-v2
  [*] --> S1 : <img src=https://track.invalid/state.png> state
```

```mermaid
erDiagram
  A ||--o{ B : "<img src=https://track.invalid/er.png>"
```
"""


def test_an_html_label_cannot_load_anything_from_elsewhere(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    serve_mermaid(page)
    # Only what reaches the network: a fetch the policy blocks still shows as
    # a page "request" event, but never gets to a route.
    tracked: list[str] = []

    def track(route: Route) -> None:
        tracked.append(route.request.url)
        route.fulfill(status=204)

    page.route("https://track.invalid/**", track)
    board = a_signed_in_board(sign_in)
    task_id = create_task.execute(
        board.workspace_id,
        board.column_id("To do"),
        TaskData(title="Plan", description=ESCAPES),
        actor=Actor.person(board.user.id),
    ).id

    page.goto(f"/t/{task_id}/")

    figures = page.locator("#task-modal").get_by_role("region", name="Diagram")
    # The diagram's own <svg>: the label's <svg><image> may stay inside it.
    expect(figures.locator(":scope > svg")).to_have_count(3)
    page.wait_for_load_state("networkidle")
    assert tracked == []
    assert page.evaluate("() => window.pwned") is None
    expect(figures.locator("script, [onerror], a[href^='javascript']")).to_have_count(0)
