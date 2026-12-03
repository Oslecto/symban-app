"""K90.1: htmx and the Inter font are served by the app, not by unpkg and
Google Fonts. Every page extends base.html, the public landing included."""

import hashlib
import re
from pathlib import Path

import pytest
from django.test import Client

from apps.boards.factories import BoardFactory, BoardMemberFactory, ColumnFactory
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, UserFactory

VENDOR = Path(__file__).parent / "static" / "vendor"
README = VENDOR / "README.md"
INTER_CSS = VENDOR / "inter" / "inter.css"

THIRD_PARTY_HOSTS = ("unpkg.com/htmx.org", "fonts.googleapis.com", "fonts.gstatic.com")
HTMX_TAG = '<script src="/static/vendor/htmx/htmx.min.js" defer></script>'
INTER_TAG = '<link rel="stylesheet" href="/static/vendor/inter/inter.css">'


def _recorded_hashes() -> dict[str, str]:
    """README rows: | `path` | source URL | `sha256` |"""
    rows = re.findall(r"^\| `([^`]+)` \| \S+ \| `([0-9a-f]{64})` \|$", README.read_text(), re.M)
    return dict(rows)


def _board_page(client: Client) -> str:
    person = UserFactory.create(username="ana", email="ana@example.com")
    board = BoardFactory.create()
    MembershipFactory.create(user=person, workspace=board.workspace, role=Role.OWNER)
    BoardMemberFactory.create(board=board, person=person)
    ColumnFactory.create(board=board)
    client.force_login(person)
    response = client.get(f"/b/{board.pk}/", follow=True)
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.integration
class TestBaseTemplateServesItsOwnAssets:
    @pytest.mark.parametrize("path", ["/", "/login/"])
    def test_public_pages_load_htmx_and_inter_from_static(
        self, client: Client, db: None, path: str
    ) -> None:
        html = client.get(path).content.decode()

        assert HTMX_TAG in html
        assert INTER_TAG in html
        for host in THIRD_PARTY_HOSTS:
            assert host not in html

    def test_the_board_loads_htmx_and_inter_from_static(self, client: Client, db: None) -> None:
        html = _board_page(client)

        assert HTMX_TAG in html
        assert INTER_TAG in html
        for host in THIRD_PARTY_HOSTS:
            assert host not in html

    def test_the_htmx_config_meta_is_unchanged(self, client: Client, db: None) -> None:
        html = client.get("/login/").content.decode()

        assert (
            '<meta name="htmx-config" content=\'{"defaultSettleDelay":0,"responseHandling":'
            '[{"code":"204","swap":false},{"code":"[23]..","swap":true},'
            '{"code":"422","swap":true},{"code":"409","swap":true},'
            '{"code":"[45]..","swap":false,"error":true},{"code":"...","swap":false}]}\'>'
        ) in html


@pytest.mark.integration
class TestVendoredFiles:
    def test_every_vendored_file_has_its_recorded_sha256(self) -> None:
        recorded = _recorded_hashes()
        on_disk = {
            path.relative_to(VENDOR).as_posix()
            for path in VENDOR.rglob("*")
            if path.is_file() and path.suffix in {".js", ".woff2"}
        }

        assert set(recorded) == on_disk
        for name, digest in recorded.items():
            assert hashlib.sha256((VENDOR / name).read_bytes()).hexdigest() == digest, name

    @pytest.mark.parametrize(
        "name", ["htmx/htmx.min.js", "inter/inter.css", "inter/inter-latin.woff2"]
    )
    def test_static_url_serves_the_file(self, client: Client, name: str) -> None:
        response = client.get(f"/static/vendor/{name}")

        assert response.status_code == 200
        assert response.getvalue() == (VENDOR / name).read_bytes()

    def test_inter_css_points_at_files_that_exist(self) -> None:
        urls = re.findall(r"url\(([^)]+)\)", INTER_CSS.read_text())

        assert len(urls) == 7
        for url in urls:
            assert (INTER_CSS.parent / url).is_file(), url

    def test_every_inter_face_swaps_and_spans_the_weights_the_app_uses(self) -> None:
        faces = re.findall(r"@font-face \{(.*?)\}", INTER_CSS.read_text(), re.S)

        assert len(faces) == 7
        for face in faces:
            assert 'font-family: "Inter";' in face
            assert "font-weight: 400 700;" in face
            assert "font-display: swap;" in face
