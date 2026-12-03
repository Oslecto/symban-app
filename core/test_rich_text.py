import time
from collections.abc import Callable
from html.parser import HTMLParser

import pytest
from markdown_it.token import Token
from markdown_it.utils import EnvType

from apps.agents.domain.entities import AgentColor
from core import rich_text
from core.rich_text import (
    HIGHLIGHT_LEXERS,
    MAX_DOCUMENT_CHARS,
    MAX_HIGHLIGHT_CHARS,
    MAX_MARKDOWN_CHARS,
    MENTION_COLORS,
    ChecklistItem,
    MentionChip,
    MentionRef,
    checklist_items,
    is_attachment_image_src,
    markdown_to_plain,
    parse_mentions,
    render_document,
    render_markdown,
    sanitize,
)

pytestmark = pytest.mark.unit


class _Tags(HTMLParser):
    """Every start tag of a fragment, with its attributes, as a browser reads it."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_data(self, data: str) -> None:
        self.text.append(data)


def tags(html: str) -> list[tuple[str, dict[str, str | None]]]:
    parser = _Tags()
    parser.feed(html)
    return parser.tags


def tag_names(html: str) -> list[str]:
    return [name for name, _ in tags(html)]


def text(html: str) -> str:
    parser = _Tags()
    parser.feed(html)
    return "".join(parser.text)


NEW_TAB = '<span class="sr-only">(opens in new tab)</span>'

UUID = "0b6f3c9e-2a41-4d8e-9f0a-1c2d3e4f5a6b"
SHOT = f"/files/{UUID}/shot.png"


class TestSyntax:
    def test_plain_text_is_a_paragraph(self) -> None:
        assert render_markdown("Looks good.") == "<p>Looks good.</p>\n"

    def test_a_single_newline_stays_a_line_break(self) -> None:
        assert render_markdown("Looks good.\nShip it") == "<p>Looks good.<br>\nShip it</p>\n"

    def test_a_blank_line_starts_a_new_paragraph(self) -> None:
        assert render_markdown("One\n\nTwo") == "<p>One</p>\n<p>Two</p>\n"

    def test_strong_em_and_strikethrough(self) -> None:
        assert render_markdown("**bold** *it* ~~gone~~") == (
            "<p><strong>bold</strong> <em>it</em> <del>gone</del></p>\n"
        )

    def test_bullet_and_numbered_lists(self) -> None:
        html = render_markdown("- a\n- b\n\n1. one\n2. two")

        assert tag_names(html) == ["ul", "li", "li", "ol", "li", "li"]
        assert text(html).split() == ["a", "b", "one", "two"]

    def test_blockquote_and_rule(self) -> None:
        assert render_markdown("> quoted\n\n---") == (
            "<blockquote>\n<p>quoted</p>\n</blockquote>\n<hr>\n"
        )

    def test_inline_code(self) -> None:
        assert render_markdown("run `make test`") == "<p>run <code>make test</code></p>\n"

    def test_fenced_code_keeps_newlines_and_drops_the_language_class(self) -> None:
        assert render_markdown("```zork\nx = 1\ny = 2\n```") == (
            "<pre><code>x = 1\ny = 2\n</code></pre>\n"
        )


class TestMermaid:
    """K356: a ```mermaid fence is marked for the browser to draw; the
    server sends only its escaped text, never diagram HTML."""

    @pytest.mark.parametrize("info", ["mermaid", "Mermaid", "MERMAID", "mermaid title"])
    def test_a_mermaid_fence_is_a_marked_pre_with_its_text(self, info: str) -> None:
        html = render_markdown(f"```{info}\ngraph TD\n  A-->B\n```")

        assert html == '<pre class="md-mermaid"><code>graph TD\n  A--&gt;B\n</code></pre>\n'

    @pytest.mark.parametrize("info", ["", "python", "mermaidx", "js mermaid"])
    def test_other_fences_stay_plain_code(self, info: str) -> None:
        html = render_markdown(f"```{info}\ngraph TD\n```")

        assert html == "<pre><code>graph TD\n</code></pre>\n"

    def test_the_class_is_only_the_renderers(self) -> None:
        # Raw HTML is off, and nh3 lets no other class onto a pre.
        assert render_markdown('<pre class="md-mermaid">x</pre>') == (
            '<p>&lt;pre class="md-mermaid"&gt;x&lt;/pre&gt;</p>\n'
        )
        assert sanitize('<pre class="md-mermaid evil">x</pre>') == '<pre class="md-mermaid">x</pre>'

    @pytest.mark.parametrize(
        ("line", "escaped"),
        [
            ("A[<script>alert(1)</script>]", "A[&lt;script&gt;alert(1)&lt;/script&gt;]"),
            ('A["<img src=x onerror=alert(1)>"]', 'A["&lt;img src=x onerror=alert(1)&gt;"]'),
            ('click A href "javascript:alert(1)"', 'click A href "javascript:alert(1)"'),
        ],
    )
    def test_html_inside_the_diagram_stays_text(self, line: str, escaped: str) -> None:
        html = render_markdown(f"```mermaid\ngraph TD\n{line}\n```")

        assert html == f'<pre class="md-mermaid"><code>graph TD\n{escaped}\n</code></pre>\n'
        assert tag_names(html) == ["pre", "code"]

    def test_the_text_around_it_does_not_change(self) -> None:
        html = render_markdown("**before**\n\n```mermaid\nA-->B\n```\n\nafter")

        assert html == (
            "<p><strong>before</strong></p>\n"
            '<pre class="md-mermaid"><code>A--&gt;B\n</code></pre>\n<p>after</p>\n'
        )

    def test_the_description_checklist_mode_marks_it_too(self) -> None:
        html = render_markdown("```mermaid\nA-->B\n```", checklist_id="d")

        assert html == '<pre class="md-mermaid"><code>A--&gt;B\n</code></pre>\n'


HL_CLASSES = {
    "hl-k", "hl-s", "hl-c", "hl-n", "hl-f", "hl-t", "hl-p", "hl-o",
    "hl-line", "hl-add", "hl-del", "hl-hunk", "hl-meta",
}  # fmt: skip


def span_classes(html: str) -> set[str]:
    return {
        name
        for tag, attrs in tags(html)
        if tag == "span"
        for name in (attrs.get("class") or "").split()
    }


class TestSyntaxHighlight:
    """K365: a fence whose language Pygments knows is coloured on the
    server, each token wrapped in one of our hl-* classes; the CSS paints
    them with the --code-* tokens. The text itself never changes."""

    def test_a_python_fence_wraps_each_kind_of_token_in_its_class(self) -> None:
        source = '```python\n@deco\ndef f(a: int) -> str:\n    return "s" if True else 1  # c\n```'

        assert render_markdown(source) == (
            '<pre><code><span class="hl-f">@deco</span>\n'
            '<span class="hl-k">def</span> <span class="hl-f">f</span>'
            '<span class="hl-o">(</span>a<span class="hl-o">:</span> <span class="hl-t">int</span>'
            '<span class="hl-o">)</span> <span class="hl-o">-&gt;</span> <span class="hl-t">str</span>'
            '<span class="hl-o">:</span>\n'
            '    <span class="hl-k">return</span> <span class="hl-s">"s"</span> '
            '<span class="hl-k">if</span> <span class="hl-n">True</span> '
            '<span class="hl-k">else</span> <span class="hl-n">1</span>  '
            '<span class="hl-c"># c</span>\n'
            "</code></pre>\n"
        )

    def test_a_json_key_is_a_property_and_its_value_a_string(self) -> None:
        html = render_markdown('```json\n{"a": "x"}\n```')

        assert html == (
            '<pre><code><span class="hl-o">{</span><span class="hl-p">"a"</span>'
            '<span class="hl-o">:</span> <span class="hl-s">"x"</span>'
            '<span class="hl-o">}</span>\n</code></pre>\n'
        )

    @pytest.mark.parametrize("info", ["python", "Python", "py", "js", "json", "bash", "sh", "sql"])
    @pytest.mark.parametrize(
        "code",
        [
            'x = {"a": [1, 2.5]}  # n\nprint(x)',
            "\n\n  leading blank lines and indent\n\n",
            "echo $HOME && ls | grep -v '<b>' > out.txt",
        ],
    )
    def test_the_text_a_reader_sees_and_copies_never_changes(self, info: str, code: str) -> None:
        plain = render_markdown(f"```zork\n{code}\n```")
        html = render_markdown(f"```{info} title\n{code}\n```")

        assert text(html) == text(plain)
        assert span_classes(html) <= HL_CLASSES

    @pytest.mark.parametrize("info", ["", "zork", "not-a-language", "mermaidx", "   "])
    def test_a_fence_without_a_known_language_stays_plain_code(self, info: str) -> None:
        html = render_markdown(f"```{info}\nx = 1  # c\n```")

        assert html == "<pre><code>x = 1  # c\n</code></pre>\n"

    def test_inline_code_is_never_coloured(self) -> None:
        assert render_markdown("`def f(): return 1`") == "<p><code>def f(): return 1</code></p>\n"

    def test_a_mermaid_fence_is_left_to_the_browser(self) -> None:
        html = render_markdown("```mermaid\ngraph TD\n  A-->B\n```")

        assert html == '<pre class="md-mermaid"><code>graph TD\n  A--&gt;B\n</code></pre>\n'

    def test_the_description_checklist_mode_keeps_the_classes(self) -> None:
        html = render_markdown("```python\nreturn 1\n```", checklist_id="d")

        assert html == (
            '<pre><code><span class="hl-k">return</span> <span class="hl-n">1</span>\n'
            "</code></pre>\n"
        )

    def test_the_plain_preview_reads_the_code_as_typed(self) -> None:
        assert markdown_to_plain("```python\nreturn 1\n```") == "return 1"


class TestDiffHighlight:
    """K365: a diff is coloured by line, not by token: each line is a
    span whose background (CSS) runs the whole width of the scroll."""

    def test_each_line_is_a_span_classed_by_its_first_characters(self) -> None:
        source = "```diff\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n-old\n+new\n same\n\n```"

        assert render_markdown(source) == (
            "<pre><code>"
            '<span class="hl-line hl-meta">--- a/x.py\n</span>'
            '<span class="hl-line hl-meta">+++ b/x.py\n</span>'
            '<span class="hl-line hl-hunk">@@ -1,2 +1,2 @@\n</span>'
            '<span class="hl-line hl-del">-old\n</span>'
            '<span class="hl-line hl-add">+new\n</span>'
            '<span class="hl-line"> same\n</span>'
            '<span class="hl-line">\n</span>'
            "</code></pre>\n"
        )

    @pytest.mark.parametrize("info", ["diff", "udiff", "DIFF"])
    def test_every_diff_alias_is_coloured_by_line(self, info: str) -> None:
        html = render_markdown(f"```{info}\n+a <b>\n```")

        assert (
            html == '<pre><code><span class="hl-line hl-add">+a &lt;b&gt;\n</span></code></pre>\n'
        )


class TestHighlightIsSafe:
    """K365: Pygments only splits the text; the renderer escapes every
    piece and nh3 lets only the fixed hl-* classes through on a span."""

    @pytest.mark.parametrize("info", ["python", "html", "js", "diff", "json"])
    @pytest.mark.parametrize(
        "code",
        [
            "<script>alert(1)</script>",
            '<img src=x onerror="alert(1)">',
            '"</span><script>alert(1)</script><span class="hl-k">"',
            '<span class="evil" style="color:red">x</span>',
            '+<a href="javascript:alert(1)">x</a>',
        ],
    )
    def test_markup_inside_the_fence_stays_text(self, info: str, code: str) -> None:
        html = render_markdown(f"```{info}\n{code}\n```")

        assert set(tag_names(html)) <= {"pre", "code", "span"}
        assert text(html) == f"{code}\n\n"  # the fence, then the newline after </pre>
        assert span_classes(html) <= HL_CLASSES
        for tag, attrs in tags(html):
            assert set(attrs) <= ({"class"} if tag == "span" else set())

    def test_the_sanitizer_drops_any_other_class_and_style_on_a_span(self) -> None:
        html = '<span class="hl-k hl-evil md-table" style="color:red">x</span>'

        assert sanitize(html) == '<span class="hl-k">x</span>'
        assert sanitize(html, checklist=True) == '<span class="hl-k">x</span>'

    def test_raw_html_cannot_bring_a_highlight_class(self) -> None:
        assert render_markdown('<span class="hl-k">x</span>') == (
            '<p>&lt;span class="hl-k"&gt;x&lt;/span&gt;</p>\n'
        )


# Inputs that made some Pygments lexer backtrack (K365 review: 60 KB of
# `"\\` took 46.7 s in actionscript, `a ` over 10 s in java), repeated.
HOSTILE_CODE = [
    '"\\',
    "a ",
    "a\n",
    " \n",
    "//",
    "/",
    "a.",
    "${",
    "<?",
    "`",
    "%",
    ":",
    "*",
    "@",
    "\\",
    "<a ",
    "-- ",
]
# Far above what the cap costs (under 100 ms on a loaded machine), far below
# what an uncapped or slow lexer takes (seconds).
HIGHLIGHT_BUDGET_S = 0.3


def _one_alias_per_lexer() -> list[str]:
    seen: dict[type, str] = {}
    for alias, lexer in sorted(HIGHLIGHT_LEXERS.items()):
        seen.setdefault(lexer, alias)
    return sorted(seen.values())


def _hostile_texts(language: str, seed: str) -> list[str]:
    """The longest text the parser takes, as one fence of `seed` and as
    many fences at the cap (each a fraction of it, if the cap were lifted)."""
    one = f"```{language}\n{(seed * MAX_MARKDOWN_CHARS)[: MAX_MARKDOWN_CHARS - 20]}\n```"
    size = min(MAX_HIGHLIGHT_CHARS, MAX_MARKDOWN_CHARS // 4)
    fence = f"```{language}\n{(seed * size)[: size - 1]}\n```\n\n"
    return [one, fence * (MAX_MARKDOWN_CHARS // len(fence))]


def _best_render_time(source: str, tries: int = 3) -> float:
    """The fastest of up to `tries` renders, stopping at the first within
    the budget: a load spike on a busy machine slows one try, a slow lexer
    slows every one."""
    best = float("inf")
    for _ in range(tries):
        start = time.perf_counter()
        render_markdown(source)
        best = min(best, time.perf_counter() - start)
        if best < HIGHLIGHT_BUDGET_S:
            break
    return best


class TestHighlightBudget:
    """K365 review: Pygments runs on every view of a card. Every language
    we highlight renders the worst text a person can store within a budget,
    so adding a slow lexer, or lifting the cap, fails here."""

    @pytest.mark.parametrize("language", _one_alias_per_lexer())
    def test_hostile_code_renders_within_the_budget(self, language: str) -> None:
        slowest = max(
            _best_render_time(text)
            for seed in HOSTILE_CODE
            for text in _hostile_texts(language, seed)
        )

        assert slowest < HIGHLIGHT_BUDGET_S

    def test_a_text_highlights_at_most_the_cap_then_shows_plain(self) -> None:
        # 9 characters ("return 1\n"), then the rest of the cap but 2: the
        # third fence no longer fits.
        small = "```python\nreturn 1\n```\n\n"
        big = f"```python\n{'x' * (MAX_HIGHLIGHT_CHARS - 12)}\n```\n\n"

        html = render_markdown(small + big + small)

        assert html.count('<span class="hl-k">return</span>') == 1
        assert html.endswith("<pre><code>return 1\n</code></pre>\n")

    def test_a_fence_over_the_cap_shows_plain(self) -> None:
        code = "return 1\n" * (MAX_HIGHLIGHT_CHARS // 9 + 1)

        assert render_markdown(f"```python\n{code}```") == f"<pre><code>{code}</code></pre>\n"

    def test_a_long_diff_is_still_coloured_by_line(self) -> None:
        code = "+a\n" * MAX_HIGHLIGHT_CHARS

        html = render_markdown(f"```diff\n{code}```")

        assert html.count('<span class="hl-line hl-add">') == MAX_HIGHLIGHT_CHARS

    @pytest.mark.parametrize("language", ["actionscript", "abap", "csharp", "make", "zork"])
    def test_a_language_off_the_list_shows_plain(self, language: str) -> None:
        assert render_markdown(f"```{language}\nreturn 1\n```") == (
            "<pre><code>return 1\n</code></pre>\n"
        )


class TestHeadings:
    @pytest.mark.parametrize(
        ("source", "tag"),
        [("# Title", "h4"), ("## Sub", "h5"), ("### Third", "h6"), ("###### Sixth", "h6")],
    )
    def test_map_below_the_modal_headings(self, source: str, tag: str) -> None:
        html = render_markdown(source)

        assert tag_names(html) == [tag]
        assert html.endswith(f"</{tag}>\n")


class TestLiteralCode:
    def test_markdown_inside_a_fence_is_not_interpreted(self) -> None:
        html = render_markdown("```\n**not bold** <b>x</b> [l](https://a.example)\n```")

        assert tag_names(html) == ["pre", "code"]
        assert text(html).strip() == "**not bold** <b>x</b> [l](https://a.example)"

    def test_markdown_inside_inline_code_is_not_interpreted(self) -> None:
        html = render_markdown("`*a* <script>`")

        assert html == "<p><code>*a* &lt;script&gt;</code></p>\n"


class TestLinks:
    def test_open_in_a_new_tab_and_say_so(self) -> None:
        html = render_markdown("[docs](https://example.com/a?b=1)")

        assert html == (
            '<p><a href="https://example.com/a?b=1" target="_blank" '
            f'rel="noopener noreferrer">docs{NEW_TAB}</a></p>\n'
        )

    @pytest.mark.parametrize("href", ["http://example.com", "mailto:ana@example.com", "/b/1/t/2/"])
    def test_allowed_destinations_keep_their_href(self, href: str) -> None:
        anchors = [attrs for name, attrs in tags(render_markdown(f"[x]({href})")) if name == "a"]

        assert anchors == [{"href": href, "target": "_blank", "rel": "noopener noreferrer"}]

    @pytest.mark.parametrize(
        "href",
        [
            "javascript:alert(1)",
            "JaVaScRiPt:alert(1)",
            "java%0ascript:alert(1)",
            "&#106;avascript:alert(1)",
            "data:text/html;base64,PHNjcmlwdD4=",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
            "ftp://example.com",
            "//evil.example/x",
            "relative/path",
        ],
    )
    def test_other_destinations_stay_literal_text(self, href: str) -> None:
        html = render_markdown(f"[x]({href})")

        assert tag_names(html) == ["p"]
        assert text(html).startswith("[x](")

    def test_a_backslash_cannot_turn_a_root_path_into_another_host(self) -> None:
        anchors = [
            attrs for name, attrs in tags(render_markdown("[x](/\\evil.example)")) if name == "a"
        ]

        assert [attrs["href"] for attrs in anchors] == ["/%5Cevil.example"]

    def test_autolinks_follow_the_same_rules(self) -> None:
        good = tags(render_markdown("<https://example.com>"))
        bad = render_markdown("<javascript:alert(1)>")

        assert (
            "a",
            {"href": "https://example.com", "target": "_blank", "rel": "noopener noreferrer"},
        ) in good
        assert bad == "<p>&lt;javascript:alert(1)&gt;</p>\n"


def hrefs(html: str) -> list[str | None]:
    return [attrs["href"] for name, attrs in tags(html) if name == "a"]


class TestBareUrls:
    """A pasted URL with no Markdown around it becomes a link (K130)."""

    def test_a_bare_https_url_is_a_link_that_opens_in_a_new_tab(self) -> None:
        url = "https://github.com/Oslecto/symban-app/pull/213"

        assert render_markdown(f"see {url}") == (
            f'<p>see <a href="{url}" target="_blank" rel="noopener noreferrer">'
            f"{url}{NEW_TAB}</a></p>\n"
        )

    def test_a_bare_http_url_is_a_link(self) -> None:
        assert hrefs(render_markdown("http://example.com")) == ["http://example.com"]

    @pytest.mark.parametrize("typed", ["www.symban.app", "WWW.Symban.app"])
    def test_a_www_url_links_to_https_and_shows_as_typed(self, typed: str) -> None:
        html = render_markdown(f"see {typed}")

        assert hrefs(html) == [f"https://{typed}"]
        assert text(html).strip() == f"see {typed}(opens in new tab)"

    @pytest.mark.parametrize("mark", [".", ",", ";", "!", "?", ":"])
    def test_punctuation_that_ends_the_sentence_stays_out_of_the_link(self, mark: str) -> None:
        html = render_markdown(f"see https://symban.app{mark} next")

        assert hrefs(html) == ["https://symban.app"]
        assert f"{NEW_TAB}</a>{mark} next" in html

    def test_query_and_fragment_stay_in_the_link(self) -> None:
        html = render_markdown("https://x.com/a?b=1&c=2#frag")

        assert hrefs(html) == ["https://x.com/a?b=1&c=2#frag"]
        assert 'href="https://x.com/a?b=1&amp;c=2#frag"' in html

    def test_surrounding_parentheses_stay_out_of_the_link(self) -> None:
        html = render_markdown("(https://symban.app)")

        assert hrefs(html) == ["https://symban.app"]
        assert html.endswith(f"{NEW_TAB}</a>)</p>\n")

    def test_balanced_parentheses_inside_the_url_stay_in_it(self) -> None:
        assert hrefs(render_markdown("(https://a.com/x_(y)), end")) == ["https://a.com/x_(y)"]

    @pytest.mark.parametrize(
        "source", ["`https://a.com`", "```\nhttps://b.com\n```", "    https://c.com"]
    )
    def test_a_url_in_code_stays_text(self, source: str) -> None:
        assert hrefs(render_markdown(source)) == []

    @pytest.mark.parametrize("source", ["[https://a.com](https://a.com)", "<https://a.com>"])
    def test_a_url_already_linked_in_markdown_is_linked_once(self, source: str) -> None:
        assert hrefs(render_markdown(source)) == ["https://a.com"]

    def test_a_bare_site_path_stays_text(self) -> None:
        assert hrefs(render_markdown("see /b/1/t/205/")) == []

    def test_a_markdown_link_to_a_site_path_is_unchanged(self) -> None:
        assert render_markdown("[card](/b/1/t/205/)") == (
            '<p><a href="/b/1/t/205/" target="_blank" rel="noopener noreferrer">'
            f"card{NEW_TAB}</a></p>\n"
        )

    @pytest.mark.parametrize(
        "source",
        [
            "see arquivo.py and core/rich_text.py",
            "symban.app",
            "javascript:alert(1)",
            "data:text/html,x",
            "http://",
            "https://.",
            "www.",
            "foohttps://a.com",
            "ana@www.example.com",
        ],
    )
    def test_text_that_is_not_a_bare_url_stays_text(self, source: str) -> None:
        assert hrefs(render_markdown(source)) == []

    def test_a_non_ascii_url_is_percent_encoded_in_the_href_only(self) -> None:
        html = render_markdown("https://a.com/ã")

        assert hrefs(html) == ["https://a.com/%C3%A3"]
        assert text(html).strip() == "https://a.com/ã(opens in new tab)"

    def test_a_url_in_emphasis_is_a_link_inside_it(self) -> None:
        html = render_markdown("**https://a.com/**")

        assert html.startswith('<p><strong><a href="https://a.com/"')

    def test_several_urls_in_one_line_are_each_a_link(self) -> None:
        html = render_markdown("see https://a.com and www.b.com, then https://c.com.")

        assert hrefs(html) == ["https://a.com", "https://www.b.com", "https://c.com"]

    def test_a_checklist_item_reads_the_same(self) -> None:
        assert checklist_items("- [ ] see https://a.com") == [
            ChecklistItem(line=0, column=3, checked=False, text="see https://a.com")
        ]

    def test_a_clickable_checklist_item_keeps_its_box_and_links_its_url(self) -> None:
        html = render_markdown("- [ ] see https://a.com", checklist_id="c")
        box = next(attrs for name, attrs in tags(html) if name == "input")

        assert "disabled" not in box
        assert box["data-text"] == "see https://a.com"
        assert hrefs(html) == ["https://a.com"]

    def test_plain_text_keeps_the_url_as_typed(self) -> None:
        assert markdown_to_plain("see https://symban.app.") == "see https://symban.app."

    def test_only_dots_after_www_stay_text(self) -> None:
        assert render_markdown("see www..") == "<p>see www..</p>\n"

    @pytest.mark.parametrize("tail", [".)" * 32_000, ")" * 64_000])
    def test_a_long_trailing_run_is_trimmed_in_linear_time(self, tail: str) -> None:
        # Review of #214: a quadratic trim held a worker for seconds per render.
        # The tail fits MAX_MARKDOWN_CHARS (K315), or the URL would not be parsed.
        started = time.perf_counter()
        html = render_markdown(f"https://a.com/{tail}")

        assert time.perf_counter() - started < 1
        assert hrefs(html) == ["https://a.com/"]


class TestHostileInput:
    @pytest.mark.parametrize(
        "source",
        [
            "<script>alert(1)</script>",
            "<style>body{display:none}</style>",
            '<iframe src="https://evil.example"></iframe>',
            '<svg onload="alert(1)"><circle/></svg>',
            '<img src="x" onerror="alert(1)">',
            '<a href="https://example.com" onclick="alert(1)">x</a>',
            '<p class="x" id="y" style="color:red" hx-get="/a" data-x="1">p</p>',
            "<!-- comment --><b>raw</b>",
        ],
    )
    def test_raw_html_is_shown_as_text_never_as_markup(self, source: str) -> None:
        html = render_markdown(source)
        # A URL inside the escaped text is a link to itself (K130), nothing more.
        linked = {"https://evil.example", "https://example.com"}

        assert [name for name in tag_names(html) if name not in ("a", "span")] == ["p"]
        assert set(hrefs(html)) <= linked
        assert text(html).replace("(opens in new tab)", "").strip() == source

    def test_an_image_from_elsewhere_is_never_an_img(self) -> None:
        html = render_markdown("![chart](https://example.com/c.png)")

        assert "img" not in tag_names(html)
        assert "chart" in text(html)

    @pytest.mark.parametrize(
        "source",
        [
            '[x](https://example.com "t\\" onmouseover=\\"alert(1))',
            '[x](https://example.com" onclick="alert(1))',
            "[x](<https://example.com onclick=alert(1)>)",
        ],
    )
    def test_link_syntax_cannot_smuggle_attributes(self, source: str) -> None:
        html = render_markdown(source)

        assert tag_names(html)[0] == "p"
        for name, attrs in tags(html):
            if name == "a":
                assert set(attrs) <= {"href", "target", "rel"}

    def test_only_allowlisted_tags_ever_come_out(self) -> None:
        source = (
            "# h\n## h\n### h\n**b** *i* ~~d~~ `c` [l](https://e.example)\n\n"
            "- [x] done\n- [ ] todo\n\n1. n\n\n> q\n\n---\n\n```\npre\n```\n\n"
            "<div><script>x</script></div> ![i](https://e.example/i.png)"
            f" ![a]({SHOT})\n\n| h |\n|:-:|\n| c |"
        )

        names = set(tag_names(render_markdown(source)))

        assert {"h4", "del", "input", "a", "pre", "img", "table", "td"} <= names
        assert names <= {
            "p", "br", "h4", "h5", "h6", "strong", "em", "del", "ul", "ol", "li",
            "blockquote", "pre", "code", "a", "span", "hr", "input", "img",
            "div", "table", "thead", "tbody", "tr", "th", "td",
        }  # fmt: skip


TABLE_SCROLL = {"class": "md-table", "tabindex": "0", "role": "region", "aria-label": "Table"}


class TestTables:
    """GFM tables (K199): a table, in a container that scrolls sideways on
    its own and can take keyboard focus, aligned by a class from a fixed set."""

    def test_a_gfm_table_renders_as_a_table(self) -> None:
        html = render_markdown("| Test | Result |\n|---|---|\n| unit | green |")

        # nh3 does not promise an attribute order: compare them as a dict.
        assert tags(html) == [
            ("div", TABLE_SCROLL),
            ("table", {}),
            ("thead", {}),
            ("tr", {}),
            ("th", {}),
            ("th", {}),
            ("tbody", {}),
            ("tr", {}),
            ("td", {}),
            ("td", {}),
        ]
        assert html.endswith(
            "<th>Test</th>\n<th>Result</th>\n</tr>\n</thead>\n<tbody>\n<tr>\n"
            "<td>unit</td>\n<td>green</td>\n</tr>\n</tbody>\n</table></div>\n"
        )

    def test_alignment_is_a_class_never_a_style(self) -> None:
        html = render_markdown("| l | c | r | n |\n|:---|:---:|---:|---|\n| 1 | 2 | 3 | 4 |")

        cells = [(name, attrs) for name, attrs in tags(html) if name in ("th", "td")]
        assert cells == [
            ("th", {"class": "md-align-left"}),
            ("th", {"class": "md-align-center"}),
            ("th", {"class": "md-align-right"}),
            ("th", {}),
            ("td", {"class": "md-align-left"}),
            ("td", {"class": "md-align-center"}),
            ("td", {"class": "md-align-right"}),
            ("td", {}),
        ]
        assert "style" not in html

    def test_cells_render_inline_markdown_and_links(self) -> None:
        html = render_markdown(
            "| a | b | c |\n|---|---|---|\n| **ok** | `make test` | [PR](https://e.example/1) |"
        )

        assert "<td><strong>ok</strong></td>" in html
        assert "<td><code>make test</code></td>" in html
        assert hrefs(html) == ["https://e.example/1"]

    def test_a_refused_link_in_a_cell_stays_literal(self) -> None:
        html = render_markdown("| a |\n|---|\n| [x](javascript:alert(1)) |")

        assert hrefs(html) == []
        assert "<td>[x](javascript:alert(1))</td>" in html

    @pytest.mark.parametrize(
        "cell",
        [
            "<script>alert(1)</script>",
            '<img src=x onerror="alert(1)">',
            '<td style="color:red" onclick="x">t</td>',
            "<table><tr><td>nested</td></tr></table>",
        ],
    )
    def test_html_in_a_cell_is_text_never_markup(self, cell: str) -> None:
        html = render_markdown(f"| a |\n|---|\n| {cell} |")

        assert tag_names(html) == ["div", "table", "thead", "tr", "th", "tbody", "tr", "td"]
        assert text(html).split() == ["a", *cell.split()]

    def test_without_a_delimiter_row_pipes_stay_text(self) -> None:
        assert render_markdown("| a | b |") == "<p>| a | b |</p>\n"


class TestChecklists:
    def test_task_items_are_disabled_checkboxes(self) -> None:
        html = render_markdown("- [x] done\n- [ ] todo")

        inputs = [attrs for name, attrs in tags(html) if name == "input"]
        assert inputs == [
            {"type": "checkbox", "checked": "", "disabled": ""},
            {"type": "checkbox", "disabled": ""},
        ]
        assert text(html).split() == ["done", "todo"]

    def test_brackets_elsewhere_are_text(self) -> None:
        html = render_markdown("[ ] not a list\n\n- see [x] later\n- [y] other")

        assert "input" not in tag_names(html)
        assert "[ ] not a list" in text(html)

    def test_numbered_task_items_too(self) -> None:
        html = render_markdown("1. [X] shipped")

        assert tag_names(html) == ["ol", "li", "input"]
        assert text(html).strip() == "shipped"

    def test_an_empty_item_is_left_alone(self) -> None:
        assert tag_names(render_markdown("-\n- [x]\n- [ ]x")) == ["ul", "li", "li", "li"]


class TestChecklistItems:
    """`checklist_items`: the checklist items the renderer shows, in document
    order, located on their source line (K34)."""

    def test_locates_each_item_with_its_state_and_raw_text(self) -> None:
        source = "Intro\n\n- [x] done\n- [ ] see [docs](/b/1/)\n1. [X] numbered"

        assert checklist_items(source) == [
            ChecklistItem(line=2, column=3, checked=True, text="done"),
            ChecklistItem(line=3, column=3, checked=False, text="see [docs](/b/1/)"),
            ChecklistItem(line=4, column=4, checked=True, text="numbered"),
        ]

    def test_items_in_code_or_plain_text_do_not_count(self) -> None:
        source = "```\n- [ ] in a fence\n```\n\n    - [ ] indented code\n\n[ ] no list\n- [ ] real"

        assert checklist_items(source) == [
            ChecklistItem(line=7, column=3, checked=False, text="real")
        ]

    def test_nested_quoted_and_indented_items(self) -> None:
        source = "- top\n  - [ ] nested\n> - [x] quoted\n\n* - [ ] inner"

        assert [(item.line, item.column, item.text) for item in checklist_items(source)] == [
            (1, 5, "nested"),
            (2, 5, "quoted"),
            (4, 5, "inner"),
        ]

    def test_counts_lines_like_the_parser_with_any_line_ending(self) -> None:
        source = "a\r\n\r- [ ] one\r\n- [x] two"

        assert [(item.line, item.text) for item in checklist_items(source)] == [
            (2, "one"),
            (3, "two"),
        ]

    def test_an_item_whose_text_starts_on_a_later_line_is_skipped(self) -> None:
        # The renderer still shows its box, read-only: there is no marker on
        # the item's own line to rewrite.
        source = "-\n  [ ] later\n- [ ] here"

        assert checklist_items(source) == [
            ChecklistItem(line=2, column=3, checked=False, text="here")
        ]

    @pytest.mark.parametrize("source", ["- \\[ ] escaped", "- &#91; ] entity"])
    def test_a_marker_spelled_otherwise_is_shown_but_not_located(self, source: str) -> None:
        # The parser joins `\\[` and `&#91;` into a plain `[`, so the box
        # shows; the line has no literal marker to rewrite, so it stays read-only.
        assert "input" in tag_names(render_markdown(source, checklist_id="c"))
        assert checklist_items(source) == []

    def test_none_in_plain_text(self) -> None:
        assert checklist_items("just text") == []


class TestInteractiveChecklist:
    """`render_markdown(source, checklist_id=...)`: the description's
    checkboxes, which the task modal posts (K34). Only this mode adds ids
    and data attributes; every other text keeps disabled boxes."""

    def test_boxes_are_enabled_and_named_by_their_text(self) -> None:
        html = render_markdown("- [x] done\n- [ ] see *docs*", checklist_id="desc-check")

        assert tags(html) == [
            ("ul", {}),
            ("li", {"class": "check-item"}),
            ("label", {"class": "check-hit"}),
            (
                "input",
                {
                    "type": "checkbox",
                    "id": "desc-check-0",
                    "data-index": "0",
                    "data-text": "done",
                    "aria-labelledby": "desc-check-0-text",
                    "checked": "",
                },
            ),
            ("span", {"class": "check-text", "id": "desc-check-0-text"}),
            ("li", {"class": "check-item"}),
            ("label", {"class": "check-hit"}),
            (
                "input",
                {
                    "type": "checkbox",
                    "id": "desc-check-1",
                    "data-index": "1",
                    "data-text": "see *docs*",
                    "aria-labelledby": "desc-check-1-text",
                },
            ),
            ("span", {"class": "check-text", "id": "desc-check-1-text"}),
            ("em", {}),
        ]
        assert text(html).split() == ["done", "see", "docs"]

    def test_the_raw_text_is_escaped_in_its_attribute(self) -> None:
        html = render_markdown('- [ ] a "quote" & <b>', checklist_id="c")

        inputs = [attrs for name, attrs in tags(html) if name == "input"]
        assert inputs[0]["data-text"] == 'a "quote" & <b>'
        assert "<b>" not in tag_names(html)

    def test_an_item_the_server_cannot_locate_stays_read_only(self) -> None:
        html = render_markdown("-\n  [ ] later\n- [ ] here", checklist_id="c")

        inputs = [attrs for name, attrs in tags(html) if name == "input"]
        assert inputs == [
            {"type": "checkbox", "disabled": ""},
            {
                "type": "checkbox",
                "id": "c-0",
                "data-index": "0",
                "data-text": "here",
                "aria-labelledby": "c-0-text",
            },
        ]

    def test_numbering_matches_checklist_items(self) -> None:
        source = "```\n- [ ] fenced\n```\n- [ ] a\n  - [x] b\n> 1. [ ] c"

        html = render_markdown(source, checklist_id="c")

        boxes = [attrs for name, attrs in tags(html) if name == "input"]
        assert [(box["data-index"], box["data-text"]) for box in boxes] == [
            (str(index), item.text) for index, item in enumerate(checklist_items(source))
        ]
        assert len(boxes) == 3

    def test_without_an_id_every_box_stays_disabled_with_no_new_attributes(self) -> None:
        html = render_markdown("- [x] done\n- [ ] todo")

        assert tags(html) == [
            ("ul", {}),
            ("li", {}),
            ("input", {"type": "checkbox", "checked": "", "disabled": ""}),
            ("li", {}),
            ("input", {"type": "checkbox", "disabled": ""}),
        ]

    def test_typed_html_still_never_becomes_markup(self) -> None:
        html = render_markdown(
            '- [ ] <input id="x" onclick="y"> <label class="check-hit">', checklist_id="c"
        )

        assert tag_names(html) == ["ul", "li", "label", "input", "span"]


class TestPlainTextComments:
    def test_old_multiline_notes_stay_legible(self) -> None:
        source = "Called the client.\nThey want a demo Friday.\nPrice: 2 * 3 = 6 <ok>"

        html = render_markdown(source)

        assert tag_names(html) == ["p", "br", "br"]
        assert text(html).strip() == source

    def test_empty_text_renders_nothing(self) -> None:
        assert render_markdown("") == ""


class TestNumberedListStart:
    def test_keeps_its_first_number(self) -> None:
        assert tags(render_markdown("3. three\n4. four"))[0] == ("ol", {"start": "3"})


class TestSanitizerAlone:
    """The second gate, fed HTML the parser would never produce."""

    def test_drops_dangerous_elements_with_their_content(self) -> None:
        html = sanitize("<p>a<script>alert(1)</script><style>p{}</style>b</p>")

        assert html == "<p>ab</p>"

    def test_unwraps_unknown_elements_keeping_their_text(self) -> None:
        html = sanitize(
            '<section><svg><circle/></svg><iframe src="x"></iframe><video src=x>t</section>'
        )

        assert html == "t"

    def test_drops_handlers_class_id_style_htmx_and_data_attributes(self) -> None:
        html = sanitize(
            '<p onclick="x" class="c" id="i" style="color:red" hx-post="/x" data-x="1">t</p>'
            '<span class="sr-only evil" onmouseover="x">n</span>'
        )

        assert html == '<p>t</p><span class="sr-only">n</span>'

    @pytest.mark.parametrize(
        "href",
        ["javascript:alert(1)", " javascript:alert(1)", "data:text/html,x", "//evil.example"],
    )
    def test_removes_disallowed_hrefs_and_forces_a_new_tab(self, href: str) -> None:
        html = sanitize(f'<a href="{href}" target="_self" rel="opener">x</a>')

        assert tags(html) == [("a", {"target": "_blank", "rel": "noopener noreferrer"})]

    def test_a_checkbox_is_always_a_disabled_checkbox(self) -> None:
        html = sanitize('<input type="text" name="n" value="v" checked onchange="x">')

        assert tags(html) == [("input", {"checked": "", "disabled": "", "type": "checkbox"})]

    def test_the_checklist_mode_keeps_only_the_boxes_own_attributes(self) -> None:
        html = sanitize(
            '<li class="check-item evil" onclick="x"><label class="check-hit" for="y">'
            '<input type="text" id="c-0" data-index="0" data-text="t" data-x="1"'
            ' aria-labelledby="c-0-text" name="n" onchange="x"></label>'
            '<span class="check-text" id="c-0-text" style="x">t</span></li><p id="p">p</p>',
            checklist=True,
        )

        assert tags(html) == [
            ("li", {"class": "check-item"}),
            ("label", {"class": "check-hit"}),
            (
                "input",
                {
                    "id": "c-0",
                    "data-index": "0",
                    "data-text": "t",
                    "aria-labelledby": "c-0-text",
                    "type": "checkbox",
                },
            ),
            ("span", {"class": "check-text", "id": "c-0-text"}),
            ("p", {}),
        ]


class TestTableSanitizer:
    """The table tags the parser never produces with attributes of their own."""

    def test_table_tags_keep_only_the_alignment_classes(self) -> None:
        html = sanitize(
            '<table style="x" border="1" onclick="x"><thead><tr class="r">'
            '<th class="md-align-center evil" style="text-align:left" align="left" scope="col">'
            'h</th></tr></thead><tbody><tr><td class="md-align-right" colspan="9"'
            ' data-x="1">c</td></tr></tbody></table>'
        )

        assert tags(html) == [
            ("table", {}),
            ("thead", {}),
            ("tr", {}),
            ("th", {"class": "md-align-center"}),
            ("tbody", {}),
            ("tr", {}),
            ("td", {"class": "md-align-right"}),
        ]

    def test_a_div_is_only_ever_the_table_scroll_container(self) -> None:
        html = sanitize(
            '<div class="md-table other" tabindex="-1" role="button" aria-label="x"'
            ' onfocus="x" style="x" id="d">t</div>'
        )

        assert tags(html) == [
            (
                "div",
                {"class": "md-table", "tabindex": "0", "role": "region", "aria-label": "Table"},
            )
        ]


class TestPlainText:
    """`markdown_to_plain`: a one-line reading of the source for clamped
    previews (card wait box, Waiting menu), where block HTML would not fit."""

    @pytest.mark.parametrize(
        ("source", "plain"),
        [
            ("Send **now**?", "Send now?"),
            ("*soft* and ~~gone~~ and `code`", "soft and gone and code"),
            ("## Status\nDraft is ready.", "Status Draft is ready."),
            ("- one\n- two\n\n1. three", "one two three"),
            ("- [x] call\n- [ ] quote", "call quote"),
            ("> quoted\n\nafter", "quoted after"),
            ("See [the doc](https://docs.example/d).", "See the doc."),
            ("```\nmake deploy\n```\nthen ship", "make deploy then ship"),
            ("line one\nline two   spaced", "line one line two spaced"),
            ("Tom \\*not em\\* &amp; Jerry", "Tom *not em* & Jerry"),
            (f"See ![the chart]({SHOT}) now", "See the chart now"),
            ("See ![a *b*](https://e.example/c.png)", "See a b"),
            ("| a | **b** |\n|---|---|\n| 1 | `2` |", "a b 1 2"),
            ("---", ""),
            ("", ""),
        ],
    )
    def test_keeps_the_words_and_drops_the_syntax(self, source: str, plain: str) -> None:
        assert markdown_to_plain(source) == plain

    def test_typed_html_stays_literal_text_for_the_template_to_escape(self) -> None:
        assert markdown_to_plain("<b>hi</b> <script>x</script>") == "<b>hi</b> <script>x</script>"

    def test_a_refused_link_stays_literal(self) -> None:
        assert markdown_to_plain("[x](javascript:alert(1))") == "[x](javascript:alert(1))"


class TestAttachmentImageSrc:
    """The one rule both gates use to let an image through (K91)."""

    @pytest.mark.parametrize(
        "src",
        [SHOT, f"/files/{UUID}/a%20b%28c%29.webp", f"/files/{UUID}/%C3%A7.png", f"/files/{UUID}/x"],
    )
    def test_an_attachment_path_is_an_image_source(self, src: str) -> None:
        assert is_attachment_image_src(src) is True

    @pytest.mark.parametrize(
        "src",
        [
            "",
            "https://evil.example/x.png",
            "//evil.example/x.png",
            "javascript:alert(1)",
            "data:image/png;base64,iVBORw0KGgo=",
            f"https://evil.example/files/{UUID}/x.png",
            f"/files/{UUID}/",
            f"/files/{UUID}/../../etc/passwd",
            f"/files/{UUID}/..",
            f"/files/{UUID}/.",
            f"/files/{UUID}/a/b.png",
            f"/files/{UUID}/a.png?x=1",
            f"/files/{UUID}/a.png#x",
            f"/files/{UUID}/a\\b.png",
            f"/files/{UUID}/a b.png",
            f"/files/{UUID.upper()}/a.png",
            "/files/not-a-uuid/a.png",
            f"/b/1/files/{UUID}/a.png",
            f" /files/{UUID}/a.png",
            f"/files/{UUID}/a.png\n",
        ],
    )
    def test_anything_else_is_not(self, src: str) -> None:
        assert is_attachment_image_src(src) is False


class TestAttachmentImages:
    """`![alt](/files/<uuid>/<name>)` shows the attachment (K91); every
    other image source stays a link or literal text, as before."""

    def test_an_attachment_becomes_a_lazy_img_inside_a_link_to_the_original(self) -> None:
        html = render_markdown(f"![the shot]({SHOT})")

        assert html == (
            f'<p><a href="{SHOT}" target="_blank" rel="noopener noreferrer">'
            f'<img src="{SHOT}" alt="the shot" loading="lazy">{NEW_TAB}</a></p>\n'
        )

    def test_the_alt_is_plain_text_and_escaped(self) -> None:
        html = render_markdown(f'![a *b* "c" <d>]({SHOT})')

        [img] = [attrs for name, attrs in tags(html) if name == "img"]
        assert img["alt"] == 'a b "c" <d>'

    def test_an_empty_alt_falls_back_to_the_file_name(self) -> None:
        html = render_markdown(f"![](/files/{UUID}/a%20b.png)")

        [img] = [attrs for name, attrs in tags(html) if name == "img"]
        assert img["alt"] == "a b.png"

    @pytest.mark.parametrize(
        "src", ["https://evil.example/x.png", "http://evil.example/x.png", "/b/1/t/2/"]
    )
    def test_any_other_allowed_source_is_a_link_named_by_the_alt(self, src: str) -> None:
        html = render_markdown(f"![chart]({src})")

        assert html == (
            f'<p><a href="{src}" target="_blank" rel="noopener noreferrer">chart{NEW_TAB}</a></p>\n'
        )

    @pytest.mark.parametrize(
        "src",
        [
            "javascript:alert(1)",
            "JaVaScRiPt:alert(1)",
            "data:image/png;base64,iVBORw0KGgo=",
            "vbscript:x",
            "//evil.example/x.png",
        ],
    )
    def test_a_refused_source_is_neither_an_img_nor_a_link(self, src: str) -> None:
        html = render_markdown(f"![x]({src})")

        assert tag_names(html) == ["p"]
        assert text(html).strip() == f"![x]({src})"

    def test_an_empty_source_is_only_its_alt(self) -> None:
        assert render_markdown("![a <b>]()") == "<p>a &lt;b&gt;</p>\n"

    @pytest.mark.parametrize(
        "src",
        [
            f"/files/{UUID}/../../etc",
            f"/files/{UUID}/a.png?x=1",
            f"/files/{UUID.upper()}/a.png",
            "/files/1/a.png",
        ],
    )
    def test_a_near_miss_of_an_attachment_path_is_only_a_link(self, src: str) -> None:
        html = render_markdown(f"![x]({src})")

        assert "img" not in tag_names(html)
        assert tag_names(html) == ["p", "a", "span"]

    def test_the_title_and_attribute_tricks_never_reach_the_img(self) -> None:
        html = render_markdown(f'![x]({SHOT} "t\\" onerror=\\"alert(1)")')

        [img] = [attrs for name, attrs in tags(html) if name == "img"]
        assert img == {"src": SHOT, "alt": "x", "loading": "lazy"}

    def test_the_description_checklist_mode_shows_it_the_same_way(self) -> None:
        html = render_markdown(f"- [ ] see ![s]({SHOT})", checklist_id="c")

        [img] = [attrs for name, attrs in tags(html) if name == "img"]
        assert img == {"src": SHOT, "alt": "s", "loading": "lazy"}

    def test_a_reference_style_image_follows_the_same_rule(self) -> None:
        html = render_markdown(f"![s][1]\n\n[1]: {SHOT}")

        assert [name for name in tag_names(html) if name == "img"] == ["img"]


class TestImageSanitizer:
    """The second gate, fed an <img> the parser would never produce."""

    def test_keeps_only_src_alt_and_a_forced_lazy_loading(self) -> None:
        html = sanitize(
            f'<img src="{SHOT}" alt="a" loading="eager" onerror="alert(1)" style="x"'
            ' width="9000" class="c" id="i" srcset="https://evil.example/x 1x" data-x="1">'
        )

        assert tags(html) == [("img", {"src": SHOT, "alt": "a", "loading": "lazy"})]

    @pytest.mark.parametrize(
        "src",
        [
            "https://evil.example/x.png",
            "javascript:alert(1)",
            "data:image/png;base64,iVBORw0KGgo=",
            f"/files/{UUID}/../../etc",
            "//evil.example/x.png",
        ],
    )
    def test_drops_any_other_src(self, src: str) -> None:
        html = sanitize(f'<img src="{src}" alt="a" onerror="alert(1)">')

        assert tags(html) == [("img", {"alt": "a", "loading": "lazy"})]

    def test_the_checklist_mode_applies_the_same_rule(self) -> None:
        html = sanitize(
            f'<img src="{SHOT}" onerror="x"><img src="https://evil.example/x">', checklist=True
        )

        assert tags(html) == [
            ("img", {"src": SHOT, "loading": "lazy"}),
            ("img", {"loading": "lazy"}),
        ]


AGENT_1 = MentionRef("agent", 1)
PERSON_3 = MentionRef("person", 3)
DESIGN = {AGENT_1: MentionChip("Design", color="orange")}
DESIGN_CHIP = '<span class="mention mention-agent mention-c-orange"><span class="mention-av"></span>Design</span>'


class TestParseMentions:
    """`parse_mentions`: the people and agents a text mentions (K115), read by
    the same parser that renders the chips, so code stays literal."""

    def test_reads_agents_and_people_in_order(self) -> None:
        source = "@[Ana](person:3), ask @[Design - Kanban](agent:12) and @[Dev](agent:2)"

        assert parse_mentions(source) == (
            PERSON_3,
            MentionRef("agent", 12),
            MentionRef("agent", 2),
        )

    def test_a_repeated_mention_counts_once_where_it_first_appears(self) -> None:
        source = "@[Dev](agent:2) @[Ana](person:3) @[Dev again](agent:2)"

        assert parse_mentions(source) == (MentionRef("agent", 2), PERSON_3)

    @pytest.mark.parametrize(
        "source",
        [
            "`@[Dev](agent:2)`",
            "```\n@[Dev](agent:2)\n```",
            "    @[Dev](agent:2)",
            "[see @[Dev](agent:2)](https://symban.app)",
            "@Dev and @dev-bot",
            "@[Dev](agent:x) @[Dev](robot:2) @[Dev](agent:0) @[](agent:2)",
            "@[Dev]\n(agent:2) @ [Dev](agent:2)",
            "\\@[Dev](agent:2)",
            "",
        ],
        ids=[
            "inline-code",
            "fenced-code",
            "indented-code",
            "inside-a-link",
            "bare-at-names",
            "malformed",
            "split",
            "escaped-at",
            "empty",
        ],
    )
    def test_code_links_and_bare_names_are_not_mentions(self, source: str) -> None:
        assert parse_mentions(source) == ()

    def test_mentions_in_quotes_lists_tables_and_checklists_count(self) -> None:
        source = (
            "> @[Ana](person:3)\n\n"
            "- [ ] @[Dev](agent:2) ships\n"
            "- **@[QA](agent:4)**\n\n"
            "| who |\n|---|\n| @[Ops](agent:5) |"
        )

        assert parse_mentions(source) == (
            PERSON_3,
            MentionRef("agent", 2),
            MentionRef("agent", 4),
            MentionRef("agent", 5),
        )

    def test_a_mention_next_to_a_link_leaves_the_link_alone(self) -> None:
        assert parse_mentions("[docs](https://symban.app) @[Dev](agent:2)") == (
            MentionRef("agent", 2),
        )


class TestMentionChips:
    """With `mentions` (who each ref names now), a mention is a chip built by
    the server; the label written in the text is never shown (K115)."""

    def test_an_agent_is_a_chip_with_its_current_name_and_color(self) -> None:
        html = render_markdown("Ask @[Old name](agent:1).", mentions=DESIGN)

        assert html == f"<p>Ask {DESIGN_CHIP}.</p>\n"

    def test_a_person_is_a_chip_without_color(self) -> None:
        html = render_markdown("@[Ana](person:3)", mentions={PERSON_3: MentionChip("Ana Lima")})

        assert html == (
            '<p><span class="mention mention-person"><span class="mention-av"></span>'
            "Ana Lima</span></p>\n"
        )

    def test_the_signed_in_person_is_marked(self) -> None:
        html = render_markdown("@[Ana](person:3)", mentions={PERSON_3: MentionChip("Ana", me=True)})

        assert '<span class="mention mention-person mention-me">' in html

    def test_an_archived_agent_says_so_in_text(self) -> None:
        chip = MentionChip("Design", color="blue", archived=True)

        html = render_markdown("@[Design](agent:1)", mentions={AGENT_1: chip})

        assert html == (
            '<p><span class="mention mention-agent mention-c-blue mention-archived">'
            '<span class="mention-av"></span>Design <span class="mention-note">(archived)</span>'
            "</span></p>\n"
        )

    def test_a_chip_with_an_image_shows_it_in_its_mini_avatar(self) -> None:
        # K219.4: the mini avatar is the photo; alt="" as the name follows it.
        photo = "/avatars/00000000-0000-4000-8000-000000000004.webp"
        chip = MentionChip("Design", color="blue", image_url=photo)

        html = render_markdown("@[Design](agent:1)", mentions={AGENT_1: chip})

        assert html == (
            '<p><span class="mention mention-agent mention-c-blue">'
            f'<span class="mention-av"><img src="{photo}" alt="" loading="lazy"></span>Design'
            "</span></p>\n"
        )

    def test_an_image_url_that_is_not_an_avatar_path_is_dropped(self) -> None:
        chip = MentionChip("Design", image_url="https://tracker.example/pixel.webp")

        html = render_markdown("@[Design](agent:1)", mentions={AGENT_1: chip})

        assert "tracker" not in html
        assert '<span class="mention-av"><img loading="lazy" alt=""></span>' in html

    def test_a_ref_that_no_longer_resolves_is_its_label_as_text(self) -> None:
        html = render_markdown("Ask @[Gone <b>bot</b>](agent:9).", mentions=DESIGN)

        assert html == "<p>Ask @Gone &lt;b&gt;bot&lt;/b&gt;.</p>\n"
        assert "agent:9" not in html

    def test_without_mentions_the_token_stays_literal_text(self) -> None:
        assert render_markdown("@[Dev](agent:1)") == "<p>@[Dev](agent:1)</p>\n"

    def test_code_stays_literal(self) -> None:
        html = render_markdown("`@[Dev](agent:1)`\n\n```\n@[Dev](agent:1)\n```", mentions=DESIGN)

        assert "mention" not in html
        assert html.count("@[Dev](agent:1)") == 2

    def test_a_mention_inside_a_link_text_stays_text_of_that_link(self) -> None:
        html = render_markdown("[ask @[Dev](agent:1)](https://symban.app)", mentions=DESIGN)

        assert hrefs(html) == ["https://symban.app"]
        assert "mention" not in html
        assert "ask @[Dev](agent:1)" in text(html)

    def test_links_and_bare_urls_around_a_mention_still_work(self) -> None:
        html = render_markdown(
            "[docs](https://a.example) @[Dev](agent:1) https://b.example", mentions=DESIGN
        )

        assert hrefs(html) == ["https://a.example", "https://b.example"]
        assert DESIGN_CHIP in html

    def test_the_chip_colors_are_the_agent_colors(self) -> None:
        assert tuple(color.value for color in AgentColor) == MENTION_COLORS

    def test_every_agent_color_has_a_chip_class(self) -> None:
        for color in MENTION_COLORS:
            chip = MentionChip("Dev", color=color)

            html = render_markdown("@[Dev](agent:1)", mentions={AGENT_1: chip})

            assert f'class="mention mention-agent mention-c-{color}"' in html

    def test_an_unknown_color_class_is_dropped_by_the_sanitizer(self) -> None:
        chip = MentionChip("Dev", color='x" onclick="alert(1)')

        html = render_markdown("@[Dev](agent:1)", mentions={AGENT_1: chip})

        assert tags(html)[1] == ("span", {"class": "mention mention-agent"})


class TestMentionXss:
    """The chip is HTML the server builds; nothing a person or an agent typed,
    names included, becomes markup (K115)."""

    @pytest.mark.parametrize(
        "name",
        [
            '<img src=x onerror="alert(1)">',
            "<script>alert(1)</script>",
            '"><svg onload=alert(1)>',
            "Dev & <b>co</b>",
        ],
    )
    def test_a_hostile_current_name_is_text(self, name: str) -> None:
        html = render_markdown(
            "@[x](agent:1)", mentions={AGENT_1: MentionChip(name, color="orange")}
        )

        assert tag_names(html) == ["p", "span", "span"]
        assert text(html) == name + "\n"

    def test_a_hostile_label_is_never_shown_for_a_resolved_ref(self) -> None:
        html = render_markdown("@[<script>alert(1)</script>](agent:1)", mentions=DESIGN)

        assert html == f"<p>{DESIGN_CHIP}</p>\n"

    def test_a_hostile_label_of_an_unresolved_ref_is_escaped_text(self) -> None:
        html = render_markdown('@[<img src=x onerror="alert(1)">](agent:7)', mentions=DESIGN)

        assert tag_names(html) == ["p"]
        assert text(html) == '@<img src=x onerror="alert(1)">\n'

    def test_a_label_cannot_smuggle_a_link_or_an_image(self) -> None:
        source = (
            "@[x](agent:7) @[![i](/files/a/b.png)](agent:1) @[[y](javascript:alert(1))](agent:1)"
        )

        html = render_markdown(source, mentions=DESIGN)

        assert "img" not in tag_names(html)
        assert "javascript" not in str(hrefs(html))

    def test_the_sanitizer_alone_drops_unknown_attributes_on_a_chip(self) -> None:
        html = sanitize(
            '<span class="mention mention-agent evil" style="color:red" onclick="x()">'
            '<span class="mention-av" aria-hidden="true"></span>Dev</span>'
        )

        assert tags(html) == [
            ("span", {"class": "mention mention-agent"}),
            ("span", {"class": "mention-av"}),
        ]


class TestMentionsInChecklists:
    """A mention in the description's clickable checklist (K34) is a chip and
    never shifts how the items are numbered."""

    SOURCE = "- [ ] @[Dev](agent:1) ships\n- [x] `@[Dev](agent:1)`\n- [ ] ask @[Ana](person:3)"

    def test_the_boxes_keep_their_indexes_and_raw_text(self) -> None:
        mentions = {**DESIGN, PERSON_3: MentionChip("Ana")}

        html = render_markdown(self.SOURCE, checklist_id="d", mentions=mentions)

        boxes = [attrs for name, attrs in tags(html) if name == "input"]
        assert [(box["data-index"], box["data-text"]) for box in boxes] == [
            ("0", "@[Dev](agent:1) ships"),
            ("1", "`@[Dev](agent:1)`"),
            ("2", "ask @[Ana](person:3)"),
        ]
        assert [item.text for item in checklist_items(self.SOURCE)] == [
            box["data-text"] for box in boxes
        ]
        assert html.count('class="mention mention-') == 2

    def test_read_only_boxes_show_chips_too(self) -> None:
        html = render_markdown("- [ ] @[Dev](agent:1)", mentions=DESIGN)

        assert DESIGN_CHIP in html and "disabled" in html


class TestMentionsInPlainText:
    """`markdown_to_plain` reads a mention as `@` and the current name."""

    def test_a_resolved_mention_is_at_its_current_name(self) -> None:
        assert markdown_to_plain("Ask @[Old](agent:1) now", mentions=DESIGN) == "Ask @Design now"

    def test_an_unresolved_mention_is_at_its_label(self) -> None:
        assert markdown_to_plain("Ask @[Gone](agent:9)", mentions=DESIGN) == "Ask @Gone"

    def test_without_mentions_the_token_stays_as_typed(self) -> None:
        assert markdown_to_plain("Ask @[Dev](agent:1)") == "Ask @[Dev](agent:1)"


class TestSizeLimit:
    """markdown-it is superlinear on some inputs (1 MB of "[" took 14.5 s,
    K315): no text longer than MAX_MARKDOWN_CHARS ever reaches it, whoever
    calls. Past the limit a text is plain text, whole."""

    HUGE = "[" * 1024 * 1024

    @pytest.fixture
    def parsed(self, monkeypatch: pytest.MonkeyPatch) -> list[int]:
        """The length of every source handed to the parser."""
        lengths: list[int] = []
        parse = rich_text._MARKDOWN.parse

        def spy(source: str, env: EnvType | None = None) -> list[Token]:
            lengths.append(len(source))
            return parse(source, env)

        monkeypatch.setattr(rich_text._MARKDOWN, "parse", spy)
        return lengths

    def test_a_text_at_the_limit_is_parsed(self, parsed: list[int]) -> None:
        html = render_markdown("**a**" + "b" * (MAX_MARKDOWN_CHARS - 5))

        assert (parsed, html.startswith("<p><strong>a</strong>")) == ([MAX_MARKDOWN_CHARS], True)

    @pytest.mark.parametrize(
        "read",
        [
            render_markdown,
            lambda source: render_markdown(source, checklist_id="d", mentions={}),
            render_document,
            markdown_to_plain,
            parse_mentions,
            checklist_items,
        ],
        ids=["render", "render-checklist", "document", "plain", "mentions", "checklist-items"],
    )
    def test_a_longer_text_never_reaches_the_parser(
        self, parsed: list[int], read: Callable[[str], object]
    ) -> None:
        read(self.HUGE)

        assert parsed == []

    def test_a_document_past_the_text_limit_is_parsed(self, parsed: list[int]) -> None:
        # K439: an attachment preview takes up to MAX_DOCUMENT_CHARS.
        source = "**a**" + "b" * MAX_MARKDOWN_CHARS

        html = render_document(source)

        assert (parsed, html.startswith("<p><strong>a</strong>")) == ([len(source)], True)

    def test_a_document_at_its_limit_is_parsed(self, parsed: list[int]) -> None:
        render_document("b" * MAX_DOCUMENT_CHARS)

        assert parsed == [MAX_DOCUMENT_CHARS]

    def test_a_longer_document_renders_whole_as_escaped_text(self, parsed: list[int]) -> None:
        source = "**<b>**" + "b" * MAX_DOCUMENT_CHARS

        html = render_document(source)

        assert (parsed, html) == ([], f"<p>**&lt;b&gt;**{'b' * MAX_DOCUMENT_CHARS}</p>")

    def test_a_longer_text_renders_whole_as_escaped_text(self) -> None:
        source = "```\n<b>x</b> **y**\r\n" + "a" * MAX_MARKDOWN_CHARS

        html = render_markdown(source)

        assert html == f"<p>```<br>\n&lt;b&gt;x&lt;/b&gt; **y**<br>\n{'a' * MAX_MARKDOWN_CHARS}</p>"

    def test_a_longer_text_reads_as_its_words(self) -> None:
        source = "# not  a\n\nheading " + "a" * MAX_MARKDOWN_CHARS

        assert markdown_to_plain(source) == f"# not a heading {'a' * MAX_MARKDOWN_CHARS}"

    def test_a_longer_text_has_no_mentions_nor_checklist_items(self) -> None:
        source = "- [ ] @[Dev](agent:1)\n" + "a" * MAX_MARKDOWN_CHARS

        assert (parse_mentions(source), checklist_items(source)) == ((), [])
