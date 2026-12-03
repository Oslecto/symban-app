import struct
from pathlib import Path

import pytest
from django.test import Client

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = sorted(
    path
    for folder in (ROOT / "apps", ROOT / "core")
    for path in folder.glob("**/templates/**/*.html")
)
LOGO_TEMPLATE = ROOT / "core" / "templates" / "core" / "includes" / "logo.html"
APPLE_TOUCH_ICON = ROOT / "core" / "static" / "apple-touch-icon.png"
FAVICON = ROOT / "core" / "static" / "favicon.svg"

# Any page that extends base.html and is reachable without signing in.
PUBLIC_PAGE = "/login/"


@pytest.mark.unit
class TestBrandInTemplates:
    """K116: the product is Symban. The old name must not come back to the UI."""

    def test_finds_the_templates(self) -> None:
        assert LOGO_TEMPLATE in TEMPLATES
        assert len(TEMPLATES) > 20

    def test_no_template_mentions_the_old_name(self) -> None:
        old = [
            str(path.relative_to(ROOT))
            for path in TEMPLATES
            if "kanban.ia" in path.read_text().lower()
        ]

        assert old == []

    def test_logo_draws_the_person_dot_and_the_agent_chip(self) -> None:
        # Logo B (K116): a violet square with a dot (a person) and a rounded
        # rectangle (an agent), painted with the accent tokens, then the name.
        logo = LOGO_TEMPLATE.read_text()

        assert '<rect width="32" height="32" rx="9.33" class="fill-accent"/>' in logo
        assert '<circle cx="10" cy="16" r="5" class="fill-accent-text"/>' in logo
        assert (
            '<rect x="17.5" y="11" width="9" height="10" rx="2.5" class="fill-accent-text"/>'
            in logo
        )
        assert logo.rstrip().endswith("Symban\n</span>")

    def test_only_the_headers_include_the_beta_mark(self) -> None:
        # K255: "beta" goes under the logo in the headers only. The logos
        # inside the sign-in cards, the error pages, the public form and the
        # e-mails stay as they are.
        including = {
            str(path.relative_to(ROOT))
            for path in TEMPLATES
            if '"core/includes/brand.html"' in path.read_text()
        }

        assert including == {
            "apps/boards/templates/boards/board.html",
            "core/templates/base.html",
            "core/templates/core/includes/site_header.html",
        }


@pytest.mark.integration
class TestIcons:
    def test_base_template_links_the_favicon_and_the_apple_touch_icon(self, client: Client) -> None:
        html = client.get(PUBLIC_PAGE).content.decode()

        assert '<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">' in html
        assert '<link rel="apple-touch-icon" href="/static/apple-touch-icon.png">' in html

    @pytest.mark.parametrize("icon", [FAVICON, APPLE_TOUCH_ICON])
    def test_static_url_serves_the_icon(self, client: Client, icon: Path) -> None:
        response = client.get(f"/static/{icon.name}")

        assert response.status_code == 200
        assert response.getvalue() == icon.read_bytes()

    def test_apple_touch_icon_is_a_180_px_png(self) -> None:
        data = APPLE_TOUCH_ICON.read_bytes()

        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        # IHDR is the first chunk: width and height, big-endian, at bytes 16-24.
        assert struct.unpack(">II", data[16:24]) == (180, 180)

    def test_sign_in_title_carries_the_brand(self, client: Client) -> None:
        html = client.get(PUBLIC_PAGE).content.decode()

        assert "<title>Sign in · Symban</title>" in html
