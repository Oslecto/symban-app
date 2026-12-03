import re
from pathlib import Path
from xml.etree import ElementTree

import pytest
from django.test import Client

from apps.agents.domain.entities import AgentColor
from apps.workspaces.factories import UserFactory
from core._contrast_helpers import contrast, contrast_with_white, mix

TOKENS_CSS = Path(__file__).parent / "static" / "css" / "tokens.css"
FAVICON = Path(__file__).parent / "static" / "favicon.svg"
APP_CSS = Path(__file__).parent / "static" / "css" / "app.css"
VENDOR_README = Path(__file__).parent / "static" / "vendor" / "README.md"

# Any page that extends base.html and is reachable without signing in: every
# other view requires login (LoginRequiredMiddleware).
PUBLIC_PAGE = "/login/"

# The approved prototype (variant B, PR #29) is the source of truth for the
# original tokens and the font: tests read it directly, so those names in
# tokens.css and base.html cannot drift from it without a red test. Tokens
# added after the prototype are pinned in APPROVED_TOKENS.
PROTOTYPE = Path(__file__).resolve().parent.parent / "docs" / "design" / "prototype-v6.html"
STYLEGUIDE = PROTOTYPE.parent / "styleguide.html"
LOGIN_TEMPLATE = Path(__file__).parent / "templates" / "core" / "login.html"
LOGO_TEMPLATE = Path(__file__).parent / "templates" / "core" / "includes" / "logo.html"
BASE_TEMPLATE = Path(__file__).parent / "templates" / "base.html"
# K90.2: the Tailwind theme left base.html for the build config.
TAILWIND_CONFIG = Path(__file__).resolve().parent.parent / "tailwind.config.js"
APPS = Path(__file__).resolve().parent.parent / "apps"
AVATAR_MENU_TEMPLATE = (
    Path(__file__).parent / "templates" / "core" / "includes" / "avatar_menu.html"
)
ASSIGNEES_TEMPLATE = APPS / "tasks" / "templates" / "tasks" / "_assignees.html"

# Shipped after the prototype (styleguide review). Not in prototype-v6.html.
APPROVED_TOKENS = {
    "--accent-hover": "#6d28d9",
    "--agent-blue": "#0369a1",
    "--agent-green": "#047857",
    "--agent-indigo": "#4338ca",
    "--agent-olive": "#4d7c0f",
    "--agent-orange": "#c2410c",
    "--agent-pink": "#be185d",
    "--agent-slate": "#475569",
    "--agent-violet": "#7c3aed",
    "--border-input": "#8a8a94",
    "--err-soft": "#fef2f2",
    "--ok-soft": "#effaf2",
    # K50: text on a solid fill, the agent initials and timeline tag, the
    # modal overlay. White in the light theme, as the templates had it.
    "--wait-text": "#fff",
    "--ok-text": "#fff",
    "--err-text": "#fff",
    "--agent-text": "#fff",
    "--agent-tag-mix": "80%",
    "--overlay": "rgba(15,15,20,.5)",
    # K219.4: the 1px ring inside a photo avatar, so a light photo keeps its
    # edge on a light surface (and a dark one on the dark theme).
    "--photo-ring": "rgba(0,0,0,.08)",
    # K158.2. Teal is the only new hex; the rest alias light-theme tokens.
    # The dark block pins the measured hexes (see DARK_TOKENS).
    "--label-violet": "var(--accent)",
    "--label-red": "var(--err)",
    "--label-amber": "var(--wait)",
    "--label-green": "var(--ok)",
    "--label-teal": "#0f766e",
    "--label-blue": "var(--agent-blue)",
    "--label-indigo": "var(--agent-indigo)",
    "--label-pink": "var(--agent-pink)",
    "--label-orange": "var(--agent-orange)",
    "--label-slate": "var(--agent-slate)",
    # K365 (approval #374): syntax highlight on the code block's --surface-2.
    "--code-keyword": "var(--accent)",
    "--code-string": "#166534",
    "--code-comment": "var(--text-3)",
    "--code-number": "#c2410c",
    "--code-function": "#0369a1",
    "--code-type": "#0f766e",
    "--code-property": "#4338ca",
    "--code-punct": "var(--text-2)",
    "--code-add": "#166534",
    "--code-del": "#991b1b",
    "--code-hunk": "#0369a1",
}

DARK = ':root[data-theme="dark"]'

# K50, approved by the owner on approval request #41 (palette: Design comment
# 2279). --agent-tag-mix is the Dev's: at 80% the tag text is 3.2:1 here.
DARK_TOKENS = {
    "color-scheme": "dark",
    "--bg": "#0f0f12",
    "--surface": "#18181c",
    "--surface-2": "#232329",
    "--border": "#2e2e36",
    "--border-strong": "#484852",
    "--border-input": "#7c7c87",
    "--text": "#ededf0",
    "--text-2": "#b4b4bd",
    "--text-3": "#9b9ba5",
    "--accent": "#a78bfa",
    "--accent-hover": "#c4b5fd",
    "--accent-soft": "#2b2145",
    "--accent-text": "#17121f",
    "--wait": "#fbbf24",
    "--wait-soft": "#2a2010",
    "--wait-border": "#94701f",
    "--wait-text": "#1c1405",
    "--ok": "#4ade80",
    "--ok-soft": "#11261a",
    "--ok-text": "#0b1f12",
    "--err": "#f87171",
    "--err-soft": "#2d1618",
    "--err-text": "#250b0b",
    "--idle": "#a1a1aa",
    "--agent-tag-mix": "55%",
    # Pinned to the light hexes: the pill mixes toward black on white, and
    # the dark --ok / --wait / --accent are too light for that recipe.
    "--label-violet": "#7c3aed",
    "--label-red": "#b91c1c",
    "--label-amber": "#b45309",
    "--label-green": "#15803d",
    "--label-teal": "#0f766e",
    "--label-blue": "#0369a1",
    "--label-indigo": "#4338ca",
    "--label-pink": "#be185d",
    "--label-orange": "#c2410c",
    "--label-slate": "#475569",
    "--code-keyword": "var(--accent)",
    "--code-string": "#4ade80",
    "--code-comment": "var(--text-3)",
    "--code-number": "#fb923c",
    "--code-function": "#7dd3fc",
    "--code-type": "#5eead4",
    "--code-property": "#a5b4fc",
    "--code-punct": "var(--text-2)",
    "--code-add": "#86efac",
    "--code-del": "#fca5a5",
    "--code-hunk": "#7dd3fc",
    "--shadow": "0 1px 2px rgba(0,0,0,.4)",
    "--shadow-lg": "0 12px 40px rgba(0,0,0,.6)",
    "--focus": "0 0 0 3px var(--surface),0 0 0 5px var(--accent)",
    "--overlay": "rgba(0,0,0,.6)",
    "--photo-ring": "rgba(255,255,255,.12)",
}

# Same in both themes: type, shape, and an agent's identity colour (with the
# white initials on it).
THEME_INDEPENDENT = {
    "--font",
    "--mono",
    "--radius-sm",
    "--radius",
    "--radius-lg",
    "--agent-text",
    *(f"--agent-{color}" for color in AgentColor),
}

# Every text pairing the templates use: AA text, 4.5:1, in both themes.
TEXT_PAIRS = [
    ("--text", "--bg"),
    ("--text", "--surface"),
    ("--text", "--surface-2"),
    ("--text", "--accent-soft"),
    ("--text", "--wait-soft"),
    ("--text", "--ok-soft"),
    ("--text", "--err-soft"),
    ("--text-2", "--bg"),
    ("--text-2", "--surface"),
    ("--text-2", "--surface-2"),
    ("--text-3", "--bg"),
    ("--text-3", "--surface"),
    ("--text-3", "--surface-2"),
    ("--accent", "--bg"),
    ("--accent", "--surface"),
    ("--accent", "--accent-soft"),
    ("--accent-text", "--accent"),
    ("--accent-text", "--accent-hover"),
    ("--wait", "--surface"),
    ("--wait", "--wait-soft"),
    ("--wait-text", "--wait"),
    ("--ok", "--surface"),
    ("--ok", "--ok-soft"),
    ("--ok-text", "--ok"),
    ("--err", "--surface"),
    ("--err", "--err-soft"),
    ("--err-text", "--err"),
    ("--idle", "--surface"),
]

# Non-text that must be seen: input borders, the focus ring and the changed
# card outline (--accent), status dots. AA for UI components, 3:1.
UI_PAIRS = [
    ("--border-input", "--bg"),
    ("--border-input", "--surface"),
    ("--border-input", "--surface-2"),
    ("--accent", "--surface-2"),
    ("--ok", "--surface"),
    ("--err", "--surface"),
    ("--wait", "--surface"),
    ("--idle", "--surface"),
]

THEMES = ["light", "dark"]

# Agent status -> token. Class names follow the status labels shown in the UI
# (working / stopped / error / waiting); the prototype abbreviates them.
STATUS_TOKENS = {
    ".st-working": "var(--ok)",
    ".st-stopped": "var(--idle)",
    ".st-error": "var(--err)",
    ".st-waiting": "var(--wait)",
}


def _declarations(css: str, selector: str) -> dict[str, str]:
    block = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert block, f"{selector} block not found"
    pairs = (decl.split(":", 1) for decl in block.group(1).split(";") if decl.strip())
    return {name.strip(): value.strip() for name, value in pairs}


@pytest.mark.unit
class TestTokensFile:
    def test_root_variables_match_the_prototype(self) -> None:
        shipped = _declarations(TOKENS_CSS.read_text(), ":root")
        prototype = _declarations(PROTOTYPE.read_text(), ":root")

        missing = sorted(prototype.keys() - shipped.keys())
        assert not missing, f"prototype tokens missing from tokens.css: {missing}"
        assert {name: shipped[name] for name in prototype} == prototype
        extra = {name: value for name, value in shipped.items() if name not in prototype}
        assert extra == APPROVED_TOKENS

    def test_styleguide_uses_shipped_tokens_only(self) -> None:
        html = STYLEGUIDE.read_text()

        assert "PROPOSED TOKENS" not in html
        assert 'id="proposed-tokens"' not in html
        person = _declarations(html, ".av")
        assert person["background"] == "var(--c)"
        assert person["color"] == "#fff"
        add_task = _declarations(html, ".colh .btn.icon")
        assert add_task["width"] == "28px"
        assert add_task["height"] == "28px"
        hover = _declarations(html, ".btn.primary:hover,.btn.primary.is-hover")
        assert hover["background"] == "var(--accent-hover)"
        assert hover["border-color"] == "var(--accent-hover)"

    def test_login_fields_and_logo_use_the_approved_tokens(self) -> None:
        login = LOGIN_TEMPLATE.read_text()
        logo = LOGO_TEMPLATE.read_text()

        assert "border-border-input" in login
        assert "border-border-strong" not in login
        assert "bg-err-soft" in login
        assert "#fef2f2" not in login
        assert "hover:bg-accent-hover" in login
        assert "hover:border-accent-hover" in login
        assert "brightness-95" not in login
        assert "h-[24px]" in logo and "w-[24px]" in logo
        assert "22px" not in logo
        config = TAILWIND_CONFIG.read_text()
        assert 'input: "var(--border-input)"' in config
        assert 'hover: "var(--accent-hover)"' in config
        assert 'soft: "var(--err-soft)"' in config

    @pytest.mark.parametrize("color", list(AgentColor))
    def test_every_agent_color_key_has_an_aa_token(self, color: AgentColor) -> None:
        # Agents store the key; the UI paints var(--agent-<key>) behind white
        # initials, so each key needs its token and AA contrast (>= 4.5:1).
        hex_color = _declarations(TOKENS_CSS.read_text(), ":root")[f"--agent-{color}"]

        assert contrast_with_white(hex_color) >= 4.5

    @pytest.mark.parametrize(("selector", "token"), STATUS_TOKENS.items())
    def test_status_class_sets_st_to_its_token(self, selector: str, token: str) -> None:
        css = TOKENS_CSS.read_text()

        assert _declarations(css, selector) == {"--st": token}


@pytest.mark.integration
class TestTokensServed:
    def test_static_url_serves_the_file(self, client: Client) -> None:
        response = client.get("/static/css/tokens.css")

        assert response.status_code == 200
        assert response.getvalue() == TOKENS_CSS.read_bytes()

    def test_base_template_links_the_file(self, client: Client) -> None:
        response = client.get(PUBLIC_PAGE)

        assert b'<link rel="stylesheet" href="/static/css/tokens.css">' in response.content

    def test_the_vendored_font_is_the_prototype_font(self) -> None:
        # K90.1: base.html serves the files Google Fonts answers for the
        # prototype's request (core/test_vendored_assets.py checks the page).
        request = re.search(
            r'href="(https://fonts\.googleapis\.com/css2\?[^"]+)"', PROTOTYPE.read_text()
        )
        assert request, "prototype font request not found"

        assert f"`{request.group(1).replace('&amp;', '&')}`" in VENDOR_README.read_text()

    def test_base_template_applies_the_font_token_to_body(self, client: Client) -> None:
        html = client.get(PUBLIC_PAGE).content.decode()

        body = re.search(r'<body class="([^"]*)"', html)
        assert body, "<body class=...> not found"
        assert "font-sans" in body.group(1).split()
        assert 'fontFamily: { sans: "var(--font)", mono: "var(--mono)" }' in (
            TAILWIND_CONFIG.read_text()
        )


@pytest.mark.integration
class TestFocusRing:
    def test_app_css_carries_the_prototype_focus_rule(self) -> None:
        # AA: focus must always be visible. The prototype's global rule is the
        # design's focus ring; app.css repeats it verbatim.
        prototype = PROTOTYPE.read_text()

        assert _declarations(APP_CSS.read_text(), ":focus-visible") == _declarations(
            prototype, ":focus-visible"
        )

    def test_home_video_keeps_the_ring_over_its_card_shadow(self) -> None:
        # .home-video sets box-shadow at the global rule's specificity and comes
        # later, so without its own :focus-visible the ring is wiped (K187 review).
        assert _declarations(APP_CSS.read_text(), ".home-video:focus-visible") == {
            "box-shadow": "var(--focus)",
            "border-radius": "var(--radius-lg)",
        }

    def test_base_template_links_app_css(self, client: Client) -> None:
        response = client.get(PUBLIC_PAGE)

        assert b'<link rel="stylesheet" href="/static/css/app.css">' in response.content


def _resolve(tokens: dict[str, str], name: str) -> str:
    """Follow var(--token) until a hex. Label tokens alias other tokens."""
    value = tokens[name]
    seen: set[str] = set()
    while value.startswith("var(") and value.endswith(")"):
        ref = value[4:-1].strip()
        assert ref not in seen and ref in tokens
        seen.add(ref)
        value = tokens[ref]
    if len(value) == 4:
        value = "#" + "".join(channel * 2 for channel in value[1:])
    return value


def _hex(token: str) -> str:
    return _color(_theme("light"), token)


def _theme(theme: str) -> dict[str, str]:
    """The tokens in effect for a theme: :root, plus the dark block on top."""
    css = TOKENS_CSS.read_text()
    tokens = _declarations(css, ":root")
    if theme == "dark":
        tokens |= _declarations(css, DARK)
    return tokens


def _color(tokens: dict[str, str], token: str) -> str:
    value = tokens[token]
    # Short hex (#fff) to long (#ffffff), as the contrast helpers read it.
    return value if len(value) == 7 else "#" + "".join(c * 2 for c in value[1:])


@pytest.mark.unit
class TestMentionStyles:
    """K115: the mention chip (core/rich_text.py) paints with tokens only."""

    def _mention_css(self) -> str:
        css = APP_CSS.read_text()
        start = css.index("/* A mention (K115")
        return css[start : css.index("/*", start + 2)]

    def test_paints_with_tokens_only(self) -> None:
        css = self._mention_css()

        assert re.findall(r"#[0-9a-fA-F]{3,6}\b|rgba?\(|\b(?:black|white)\b(?!-)", css) == []

    @pytest.mark.parametrize("color", list(AgentColor))
    def test_every_agent_color_has_its_class(self, color: AgentColor) -> None:
        css = _declarations(self._mention_css(), f".mention-c-{color}")

        assert css == {"--c": f"var(--agent-{color})"}

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize(
        ("selector", "text", "background"),
        [
            (".md .mention", "--text", "--surface-2"),
            (".md .mention-me", "--accent", "--accent-soft"),
            (".md .mention-archived", "--text-2", "--surface-2"),
        ],
    )
    def test_the_chip_text_is_aa(
        self, selector: str, text: str, background: str, theme: str
    ) -> None:
        css = _declarations(self._mention_css(), selector)
        tokens = _theme(theme)

        assert css["color"] == f"var({text})"
        assert contrast(_color(tokens, text), _color(tokens, background)) >= 4.5


@pytest.mark.unit
class TestMentionAutocompleteStyles:
    """K115.6: the @ autocomplete's list (tasks/mentions.js) paints with
    tokens only, its text is AA and its rows are 44px targets on a phone."""

    def _css(self) -> str:
        css = APP_CSS.read_text()
        start = css.index("/* The @ autocomplete (K115.6")
        return css[start : css.index("/*", start + 2)]

    def test_paints_with_tokens_only(self) -> None:
        css = self._css()

        assert re.findall(r"#[0-9a-fA-F]{3,6}\b|rgba?\(|\b(?:black|white)\b(?!-)", css) == []

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize(
        ("selector", "text", "background"),
        [
            (".mention-opt", "--text", "--surface"),
        ],
    )
    def test_the_text_is_aa(self, selector: str, text: str, background: str, theme: str) -> None:
        css = _declarations(self._css(), selector)
        tokens = _theme(theme)

        assert css["color"] == f"var({text})"
        assert contrast(_color(tokens, text), _color(tokens, background)) >= 4.5

    @pytest.mark.parametrize("theme", THEMES)
    def test_the_active_option_is_aa_and_marked_by_more_than_color(self, theme: str) -> None:
        css = _declarations(self._css(), ".mention-opt[aria-selected=true]")
        tokens = _theme(theme)

        assert css == {"background": "var(--accent-soft)", "border-left-color": "var(--accent)"}
        assert contrast(_color(tokens, "--text"), _color(tokens, "--accent-soft")) >= 4.5
        assert contrast(_color(tokens, "--accent"), _color(tokens, "--accent-soft")) >= 3

    def test_a_phone_gets_the_full_width_and_44px_rows(self) -> None:
        # The list is position:fixed (K231), so 100% would run edge to edge of
        # the viewport; the usable width keeps the script's 8px edge each side.
        css = self._css()
        phone = css[css.index("@media (max-width:480px)") :]
        desktop = _declarations(css, ".mention-list")

        assert desktop["width"] == "340px"
        assert desktop["max-width"] == "calc(100vw - 16px)"
        assert _declarations(phone, ".mention-list") == {"width": "calc(100vw - 16px)"}
        assert _declarations(phone, ".mention-opt") == {"min-height": "44px"}


@pytest.mark.unit
class TestTimelineStyles:
    def _timeline_css(self) -> str:
        css = APP_CSS.read_text()
        return css[css.index("/* Task timeline") :]

    def test_paints_with_tokens_only(self) -> None:
        css = self._timeline_css()

        assert re.findall(r"#[0-9a-fA-F]{3,6}\b|rgba?\(|\b(?:black|white)\b(?!-)", css) == []

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize("color", list(AgentColor))
    def test_the_agent_tag_is_aa_on_its_tint(self, color: AgentColor, theme: str) -> None:
        # .tl-tag-agent: the agent color mixed with --text (--agent-tag-mix
        # of agent), on its 14% tint over --surface (the styleguide's rule).
        css = _declarations(self._timeline_css(), ".tl-tag-agent")
        assert css == {
            "background": "color-mix(in srgb,var(--c) 14%,var(--surface))",
            "color": "color-mix(in srgb,var(--c) var(--agent-tag-mix),var(--text))",
        }
        tokens = _theme(theme)
        agent = _color(tokens, f"--agent-{color}")
        weight = float(tokens["--agent-tag-mix"].removesuffix("%")) / 100
        text = mix(agent, _color(tokens, "--text"), weight)
        tint = mix(agent, _color(tokens, "--surface"), 0.14)

        assert contrast(text, tint) >= 4.5

    def test_the_agent_avatar_initials_use_the_agent_text_token(self) -> None:
        # --accent-text turns dark in the dark theme; agent colours do not.
        css = _declarations(self._timeline_css(), ".tl-avatar-agent")

        assert css["color"] == "var(--agent-text)"

    def test_event_lines_and_times_are_aa_on_the_modal(self) -> None:
        assert contrast(_hex("--text-3"), _hex("--bg")) >= 4.5


@pytest.mark.unit
class TestMarkdownStyles:
    def test_md_block_sets_the_text_color_token(self) -> None:
        # Design review (K32.1): rendered Markdown uses the body text token
        # on every surface, whatever color its container sets.
        assert _declarations(APP_CSS.read_text(), ".md") == {
            "white-space": "normal",
            "overflow-wrap": "anywhere",
            "font-size": "13px",
            "line-height": "1.5",
            "color": "var(--text)",
        }

    def test_a_table_scrolls_in_its_own_box_with_3_to_1_grid_lines(self) -> None:
        # K199: a wide table scrolls inside .md-table, not the page; its grid
        # uses --border-input (3:1 in both themes, UI_PAIRS), its header text
        # the body text token on --surface-2 (AA, TEXT_PAIRS).
        css = APP_CSS.read_text()

        assert _declarations(css, ".md .md-table")["overflow-x"] == "auto"
        assert _declarations(css, ".md .md-table")["max-width"] == "100%"
        assert _declarations(css, ".md th,.md td")["border"] == "1px solid var(--border-input)"
        assert _declarations(css, ".md th,.md td")["overflow-wrap"] == "normal"
        assert _declarations(css, ".md th") == {
            "background": "var(--surface-2)",
            "color": "var(--text)",
            "font-weight": "600",
        }
        assert _declarations(css, ".md .md-align-center") == {"text-align": "center"}
        assert _declarations(css, ".md .md-align-right") == {"text-align": "right"}

    def test_pre_wrap_is_kept_only_for_plain_timeline_text(self) -> None:
        # K32.3: every bubble text is a .md block now (line breaks are <br>);
        # pre-wrap stays for any plain .tl-text and the plain quote lead,
        # and <pre> inside Markdown keeps its own spacing.
        css = APP_CSS.read_text()

        # A leading newline: the rule itself, not `.tl-bubble-superseded .tl-text`.
        assert "white-space" not in _declarations(css, "\n.tl-text")
        assert _declarations(css, "\n.tl-text:not(.md)") == {"white-space": "pre-wrap"}
        assert _declarations(css, "\n.tl-quote")["white-space"] == "pre-wrap"
        assert _declarations(css, ".md pre")["white-space"] == "pre"

    def test_superseded_bubble_text_is_still_struck_through(self) -> None:
        assert _declarations(APP_CSS.read_text(), ".tl-bubble-superseded .tl-text") == {
            "color": "var(--text-2)",
            "text-decoration": "line-through",
            "text-decoration-color": "var(--text-3)",
        }


# K365: the class core/rich_text.py gives a token -> the token it is painted
# with. The text sits on the code block's --surface-2 in both themes.
CODE_COLORS = {
    ".md .hl-k": "--code-keyword",
    ".md .hl-s": "--code-string",
    ".md .hl-c": "--code-comment",
    ".md .hl-n": "--code-number",
    ".md .hl-f": "--code-function",
    ".md .hl-t": "--code-type",
    ".md .hl-p": "--code-property",
    ".md .hl-o": "--code-punct",
    ".md .hl-hunk": "--code-hunk",
}
# A diff line's text token -> the status colour its background is tinted with.
DIFF_LINES = {".md .hl-add": ("--code-add", "--ok"), ".md .hl-del": ("--code-del", "--err")}
DIFF_TINT = 0.16


@pytest.mark.unit
class TestCodeHighlight:
    """K365: highlighted code paints only with --code-* tokens, AA (4.5:1)
    on the code block in both themes, and a diff line's background runs the
    whole width of the scroll."""

    @pytest.mark.parametrize(("selector", "token"), CODE_COLORS.items())
    def test_each_class_is_painted_with_its_token(self, selector: str, token: str) -> None:
        assert _declarations(APP_CSS.read_text(), selector)["color"] == f"var({token})"

    def test_a_comment_is_also_italic(self) -> None:
        assert _declarations(APP_CSS.read_text(), ".md .hl-c")["font-style"] == "italic"

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize("token", sorted(set(CODE_COLORS.values())))
    def test_token_is_aa_on_the_code_block(self, theme: str, token: str) -> None:
        tokens = _theme(theme)

        assert contrast(_resolve(tokens, token), _resolve(tokens, "--surface-2")) >= 4.5

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize(("selector", "colors"), DIFF_LINES.items())
    def test_a_diff_line_is_aa_on_its_tinted_background(
        self, theme: str, selector: str, colors: tuple[str, str]
    ) -> None:
        text, tint = colors
        rule = _declarations(APP_CSS.read_text(), selector)
        tokens = _theme(theme)
        background = mix(_resolve(tokens, tint), _resolve(tokens, "--surface-2"), DIFF_TINT)

        assert rule == {
            "background": f"color-mix(in srgb,var({tint}) 16%,var(--surface-2))",
            "color": f"var({text})",
        }
        assert contrast(_resolve(tokens, text), background) >= 4.5

    def test_a_diff_line_background_follows_the_horizontal_scroll(self) -> None:
        # The code grows to the widest line, and each line fills it edge to
        # edge (through the pre's 10px padding), so the tint scrolls along.
        css = APP_CSS.read_text()

        assert _declarations(css, ".md pre code:has(.hl-line)") == {
            "display": "inline-block",
            "min-width": "100%",
        }
        assert _declarations(css, ".md .hl-line") == {
            "display": "block",
            "margin": "0 -10px",
            "padding": "0 10px",
        }


@pytest.mark.unit
class TestChangedCardOutline:
    """K40: a card others just changed gets 2px of --accent (its 1px border
    plus a 1px ring), no new colour and no animation."""

    def test_is_two_pixels_of_the_accent_token(self) -> None:
        css = _declarations(APP_CSS.read_text(), "article[data-card].card-updated")

        assert css == {"border-color": "var(--accent)", "box-shadow": "0 0 0 1px var(--accent)"}

    @pytest.mark.parametrize("background", ["--surface-2", "--surface"])
    def test_reaches_3_to_1_against_the_column_and_the_card(self, background: str) -> None:
        # AA for non-text: the column behind the card, and the card itself.
        assert contrast(_hex("--accent"), _hex(background)) >= 3


@pytest.mark.unit
class TestDarkTheme:
    """K50: the dark palette, and the same AA pairs measured in both themes."""

    def test_dark_block_carries_the_approved_values(self) -> None:
        assert _declarations(TOKENS_CSS.read_text(), DARK) == DARK_TOKENS

    def test_dark_block_overrides_every_theme_dependent_token(self) -> None:
        light = _declarations(TOKENS_CSS.read_text(), ":root").keys()
        dark = _declarations(TOKENS_CSS.read_text(), DARK).keys() - {"color-scheme"}

        assert sorted(light - THEME_INDEPENDENT) == sorted(dark)

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize(("foreground", "background"), TEXT_PAIRS)
    def test_text_pair_is_aa(self, theme: str, foreground: str, background: str) -> None:
        tokens = _theme(theme)

        assert contrast(_color(tokens, foreground), _color(tokens, background)) >= 4.5

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize(("foreground", "background"), UI_PAIRS)
    def test_ui_pair_reaches_3_to_1(self, theme: str, foreground: str, background: str) -> None:
        tokens = _theme(theme)

        assert contrast(_color(tokens, foreground), _color(tokens, background)) >= 3

    def test_dark_focus_ring_has_a_surface_gap_and_an_accent_ring(self) -> None:
        # The light ring's #fff gap would glow on the dark surface.
        dark = _theme("dark")

        assert dark["--focus"] == "0 0 0 3px var(--surface),0 0 0 5px var(--accent)"
        assert contrast(_color(dark, "--accent"), _color(dark, "--surface")) >= 3

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize("color", list(AgentColor))
    def test_agent_initials_are_aa(self, theme: str, color: AgentColor) -> None:
        tokens = _theme(theme)

        ratio = contrast(_color(tokens, "--agent-text"), _color(tokens, f"--agent-{color}"))
        assert ratio >= 4.5

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize("color", list(AgentColor))
    def test_agent_assignee_chip_name_is_aa(self, theme: str, color: AgentColor) -> None:
        # tasks/_assignees.html tints an agent's chip 7% over --surface. Over
        # #fff (as it was) the dark chip turned white under --text: 1.1:1.
        chip = ASSIGNEES_TEMPLATE.read_text()
        assert "#fff" not in chip
        assert "7%, var(--surface))" in chip
        tokens = _theme(theme)
        tint = mix(_color(tokens, f"--agent-{color}"), _color(tokens, "--surface"), 0.07)

        assert contrast(_color(tokens, "--text"), tint) >= 4.5

    def test_modal_overlays_use_the_overlay_token(self) -> None:
        css = APP_CSS.read_text()

        assert _declarations(css, ".task-modal::backdrop") == {"background": "var(--overlay)"}
        assert _declarations(css, ".new-board-dialog::backdrop") == {"background": "var(--overlay)"}

    def test_error_badge_on_the_avatar_uses_the_err_text_token(self) -> None:
        css = _declarations(APP_CSS.read_text(), ".avatar-signal.st-error")

        assert css["color"] == "var(--err-text)"


# A solid theme fill (the fill turns light in the dark theme) under fixed
# white: text, or a white SVG stroke or fill.
WHITE_ON_FILL = re.compile(
    r'class="[^"]*\bbg-(?:accent|wait|ok|err)\b(?!-)[^"]*\btext-white\b'
    r'|class="[^"]*\btext-white\b[^"]*\bbg-(?:accent|wait|ok|err)\b(?!-)'
    r'|(?:stroke|fill)="#fff"'
)
TEMPLATES = sorted(
    [*Path(__file__).parent.glob("templates/**/*.html"), *APPS.glob("*/templates/**/*.html")]
)


@pytest.mark.unit
class TestTemplatesFollowTheTheme:
    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda path: path.name)
    def test_no_fixed_white_on_a_theme_fill(self, template: Path) -> None:
        assert WHITE_ON_FILL.findall(template.read_text()) == []

    def test_base_layout_paints_with_tokens(self) -> None:
        base = BASE_TEMPLATE.read_text()

        assert re.findall(r"\b(?:bg-white|text-gray-\d+|border-gray-\d+)\b", base) == []
        assert "min-h-screen bg-surface text-text" in base
        config = TAILWIND_CONFIG.read_text()
        assert 'borderColor: { DEFAULT: "var(--border)" }' in config
        assert 'text: "var(--wait-text)"' in config

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda path: path.name)
    def test_no_focus_ring_through_tailwind_arbitrary_shadow(self, template: Path) -> None:
        # The Tailwind CDN reads shadow-[var(...)] as a shadow colour, so a
        # focus ring written that way never shows (K50 review, K91.3).
        assert re.findall(r"focus(?:-visible|-within)?:shadow-\[var\(", template.read_text()) == []

    def test_theme_picker_paints_its_states_in_app_css(self) -> None:
        menu = AVATAR_MENU_TEMPLATE.read_text()
        css = APP_CSS.read_text()

        assert "shadow-[var(" not in menu.split("data-theme-picker", 1)[1]
        assert _declarations(css, "[data-theme-picker] input:focus-visible+span") == {
            "box-shadow": "var(--focus)"
        }
        assert _declarations(css, "[data-theme-picker] input:checked+span") == {
            "background": "var(--surface)",
            "color": "var(--text)",
            "box-shadow": "var(--shadow),0 0 0 1px var(--border)",
        }

    def test_status_pulse_halo_uses_the_ok_token(self) -> None:
        pulse = re.search(r"@keyframes status-pulse\{(.*?)\}\}", APP_CSS.read_text())
        assert pulse, "status-pulse keyframes not found"

        assert re.findall(r"rgba?\(|#[0-9a-fA-F]{3,6}\b", pulse.group(1)) == []
        assert "var(--ok)" in pulse.group(1)

    def test_logo_symbol_uses_the_accent_text_token(self) -> None:
        # K116: the SVG mark paints with token classes, never a fixed colour.
        logo = LOGO_TEMPLATE.read_text()

        assert re.findall(r"#[0-9a-fA-F]{3,6}\b|\bwhite\b", logo) == []
        assert logo.count('class="fill-accent-text"') == 2


@pytest.mark.integration
class TestThemeScript:
    """K50: the theme is set on <html> before any stylesheet loads, so the
    page never paints in the wrong theme first."""

    def test_head_resolves_the_theme_before_the_first_stylesheet(self, client: Client) -> None:
        html = client.get(PUBLIC_PAGE).content.decode()

        script = html.find("document.documentElement.dataset.theme")
        first_css = html.find('<link rel="stylesheet"')
        assert 0 < script < first_css
        assert '<meta name="color-scheme" content="light dark">' in html
        assert 'matchMedia("(prefers-color-scheme: dark)")' in html
        assert 'localStorage.getItem("theme")' in html

    @pytest.mark.django_db
    def test_signed_in_menu_offers_the_three_choices(self, client: Client) -> None:
        # An app page (the welcome): base.html's header and account menu.
        client.force_login(UserFactory.create())

        html = client.get("/boards/welcome/").content.decode()

        fieldset = re.search(r"<fieldset[^>]*data-theme-picker.*?</fieldset>", html, re.S)
        assert fieldset, "theme picker not found in the account menu"
        assert re.findall(r'name="theme" value="(\w+)"', fieldset.group(0)) == [
            "system",
            "light",
            "dark",
        ]
        assert '<script src="/static/js/theme.js" defer></script>' in html


@pytest.mark.unit
class TestWorkingWord:
    """K124: the card's green "working" (text-ok, tasks/_card.html) is text,
    so 4.5:1 in both themes, on the card and on the waiting card, whose
    background starts at --wait-soft."""

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize("background", ["--surface", "--wait-soft"])
    def test_reaches_4_5_to_1_on_the_card_and_the_waiting_card(
        self, background: str, theme: str
    ) -> None:
        tokens = _theme(theme)

        assert contrast(_color(tokens, "--ok"), _color(tokens, background)) >= 4.5


@pytest.mark.unit
class TestFavicon:
    """K116: an SVG reads no CSS variables, so favicon.svg copies the accent
    hex values. K275 (the owner): one version only, the light accent square with
    the white symbols, whatever the browser's theme; the dark variant made it
    a lilac square with dark symbols on a dark tab."""

    def _fills(self) -> dict[str, str]:
        # The shapes in drawing order: the square, the person, the agent. Not
        # strict: a missing or extra fill shows up as a dict diff in the
        # assertion below, not as a ValueError here.
        shapes = [el for el in ElementTree.parse(FAVICON).getroot() if el.get("fill")]
        names = ("sq", "person", "agent")
        fills = {name: el.get("fill", "") for name, el in zip(names, shapes, strict=False)}
        return {name: _color(fills, name) for name in fills}

    def test_square_and_symbols_are_the_light_accent_tokens(self) -> None:
        tokens = _theme("light")

        assert self._fills() == {
            "sq": _color(tokens, "--accent"),
            "person": _color(tokens, "--accent-text"),
            "agent": _color(tokens, "--accent-text"),
        }

    def test_does_not_follow_the_browser_theme(self) -> None:
        assert "prefers-color-scheme" not in FAVICON.read_text()

    def test_symbol_reaches_3_to_1_on_the_square(self) -> None:
        fills = self._fills()

        assert contrast(fills["person"], fills["sq"]) >= 3


LABEL_KEYS = (
    "violet",
    "red",
    "amber",
    "green",
    "teal",
    "blue",
    "indigo",
    "pink",
    "orange",
    "slate",
)


@pytest.mark.unit
class TestLabelPills:
    """K158.2: soft-tint pills. Text on the tint is AA; the dot is not the
    only signal, and it stays visible on white."""

    def test_uses_the_soft_tint_recipe(self) -> None:
        css = APP_CSS.read_text()
        rule = _declarations(css, ".label")

        assert rule["background"] == "color-mix(in srgb,var(--c) 14%,#fff)"
        assert rule["color"] == "color-mix(in srgb,var(--c) 80%,#000)"
        assert rule["border"] == "1px solid color-mix(in srgb,var(--c) 30%,#fff)"
        assert _declarations(css, ".label:before")["background"] == "var(--c)"
        assert _declarations(css, ".label:before")["width"] == "6px"

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize("key", LABEL_KEYS)
    def test_text_on_its_tint_is_aa_and_the_dot_is_visible_on_white(
        self, key: str, theme: str
    ) -> None:
        base = _resolve(_theme(theme), f"--label-{key}")
        text = mix(base, "#000000", 0.80)
        fill = mix(base, "#ffffff", 0.14)

        assert contrast(text, fill) >= 4.5
        assert contrast_with_white(base) >= 4.5


@pytest.mark.unit
class TestNoZoomOnFocus:
    """K297: iOS zooms in when a text control under 16px takes focus. On
    phones and touch screens every text control is 16px; desktop keeps its
    sizes, and pinch zoom stays allowed."""

    def _block(self) -> str:
        css = APP_CSS.read_text()
        start = css.find("@media (max-width:639px),(pointer:coarse){")
        assert start >= 0, "the phone and touch screen media block is missing"
        return css[start : css.index("}\n}", start) + 3]

    def test_text_controls_are_16px_on_phones_and_touch_screens(self) -> None:
        block = self._block()

        assert ":is(input:not([type=checkbox],[type=radio]," in block
        assert "textarea,select)" in block
        assert _declarations(block, ":not(#task-title-input)") == {"font-size": "16px!important"}

    def test_pinch_zoom_stays_allowed(self) -> None:
        base = (Path(__file__).parent / "templates" / "base.html").read_text()

        assert '<meta name="viewport" content="width=device-width, initial-scale=1.0">' in base
        assert "maximum-scale" not in base and "user-scalable" not in base
