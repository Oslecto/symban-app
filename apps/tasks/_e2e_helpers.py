"""Builders shared by the browser (e2e) tests of a card (K278.2): the data
a test does not click through (that is K278.1's board test), made with the
same use cases the UI calls."""

import base64
import hashlib
import io
import re
import tarfile
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from django.contrib.auth.models import User
from playwright.sync_api import Locator, Page, Route

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.card_fields import FieldInput
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns, set_board_fields
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task
from apps.workspaces._accept_helpers import a_user, own_workspace


@dataclass(frozen=True)
class SignedInBoard:
    """A board with the default columns ("To do", "Doing", "Done") of the signed-in
    person's workspace, with one agent on it."""

    user: User
    workspace_id: int
    board_id: int
    agent_id: int

    def column_id(self, name: str) -> int:
        columns = list_columns.execute(self.workspace_id, self.board_id)
        return next(column.id for column in columns if column.name == name)

    def task(self, title: str, column: str = "To do") -> int:
        data = TaskData(title=title)
        actor = Actor.person(self.user.id)
        return create_task.execute(self.workspace_id, self.column_id(column), data, actor=actor).id


def a_signed_in_board(
    sign_in: Callable[[User], None], fields: tuple[FieldInput, ...] = (), agent: str = "Coder"
) -> SignedInBoard:
    user = a_user()
    workspace_id = own_workspace(user).id
    board = create_board.execute(workspace_id, BoardData(name="Launch"))
    if fields:
        set_board_fields.execute(workspace_id, board.id, list(fields), actor=Actor.person(user.id))
    agent_id = AgentFactory.create(board_id=board.id, name=agent).id
    sign_in(user)
    return SignedInBoard(user, workspace_id, board.id, agent_id)


def column(page: Page, name: str) -> Locator:
    return page.locator("section[data-column]").filter(
        has=page.locator("[data-column-name]", has_text=re.compile(f"^{name}$"))
    )


def card_in(page: Page, column_name: str, title: str) -> Locator:
    return column(page, column_name).locator("ol[data-cards] > li", has_text=title)


# The version core/static/js/mermaid.js imports, and its npm tarball's
# integrity as the registry publishes it.
MERMAID = "mermaid@12.3.0"
TARBALL = "https://registry.npmjs.org/mermaid/-/mermaid-12.3.0.tgz"
# A public checksum, not a secret: detect-secrets reads it as a high-entropy string.
INTEGRITY = "sha512-4113TdXeLAsMruJ79OpFL5O8+LTFXhQqZ260rF3tgUmiNAtRm4Uume04I+65PRN6yZ69J4f8rVYWW8zRk65UYw=="  # pragma: allowlist secret
CACHE = Path.home() / ".cache" / "symban-e2e" / MERMAID


def _package() -> Path:
    """The cached npm package of MERMAID, downloaded on first use."""
    package = CACHE / "package"
    if not package.is_dir():
        with urllib.request.urlopen(TARBALL, timeout=60) as answer:
            data = answer.read()
        digest = base64.b64encode(hashlib.sha512(data).digest()).decode()
        assert f"sha512-{digest}" == INTEGRITY, "the downloaded tarball is not the pinned one"
        CACHE.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            archive.extractall(CACHE, filter="data")
    return package


def serve_mermaid(page: Page) -> None:
    """Answers the pinned Mermaid library from the local cache, never the CDN (K356)."""
    package = _package()

    def fulfill(route: Route) -> None:
        path = route.request.url.split(f"/{MERMAID}/", 1)[1].split("?", 1)[0]
        file = (package / path).resolve()
        if not file.is_relative_to(package.resolve()) or not file.is_file():
            route.fulfill(status=404)
            return
        route.fulfill(
            body=file.read_bytes(),
            content_type="text/javascript",
            headers={"access-control-allow-origin": "*"},
        )

    page.route(f"https://unpkg.com/{MERMAID}/**", fulfill)
