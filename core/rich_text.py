"""Markdown → safe HTML for display (K32).

Stored text (comments and task descriptions) stays raw Markdown: the
database, MCP tools and outgoing webhooks never see HTML. This module is the
only place that turns it into HTML, for templates, through the `markdown`
filter (core/templatetags/rich_text.py).

Two independent gates, so neither one alone has to be perfect:

1. markdown-it parses with raw HTML off, so any `<tag>` a user types comes out
   escaped, and only links whose destination passes `is_allowed_href` become
   links (the rest stay literal text). An image shows in place only when its
   source is an attachment (`is_attachment_image_src`, K91); any other
   allowed source becomes a link.
2. nh3 (an HTML5 parser-based sanitizer, not regex) then keeps only the
   allowlisted tags and attributes, re-checks every href and img src and
   forces `target="_blank" rel="noopener noreferrer"` and `loading="lazy"`.
   Only its output is safe.

Checklist boxes are read-only everywhere except the task description (K34),
which renders with a `checklist_id`: its boxes are enabled and carry the
item's index and raw text, which `checklist_items` reads back with the same
parser, so the page and the server always number items alike.
"""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from operator import itemgetter
from typing import Literal
from urllib.parse import unquote, urlsplit

import nh3
from markdown_it import MarkdownIt
from markdown_it.common.utils import escapeHtml
from markdown_it.renderer import RendererHTML
from markdown_it.rules_core import StateCore
from markdown_it.rules_inline import StateInline
from markdown_it.token import Token
from markdown_it.utils import EnvType, OptionsDict
from pygments.lexer import Lexer
from pygments.lexers import (
    BashLexer,
    CLexer,
    CppLexer,
    CssLexer,
    DockerLexer,
    GoLexer,
    HtmlLexer,
    IniLexer,
    JavaLexer,
    JavascriptLexer,
    JsonLexer,
    KotlinLexer,
    LuaLexer,
    PhpLexer,
    PythonLexer,
    RubyLexer,
    RustLexer,
    SqlLexer,
    SwiftLexer,
    TOMLLexer,
    TypeScriptLexer,
    XmlLexer,
    YamlLexer,
)
from pygments.token import (
    Comment,
    Keyword,
    Name,
    Number,
    Operator,
    Punctuation,
    String,
    _TokenType,
)

ALLOWED_SCHEMES = frozenset({"http", "https", "mailto"})

# markdown-it is superlinear on some inputs (nested brackets): 1 MB of "["
# took 14.5 s, the worst 64 KiB measured ("![" repeated) 0.7 s and 100 KiB
# 1.2 s (K315). The longest stored text with a limit is a playbook (20 000);
# a task description has none and an attachment preview reads 1 MB. Past
# this, the parser never sees the text: it is plain text, whole and linear,
# not its formatted start (a cut can leave a code fence open, and the rest
# would be gone).
MAX_MARKDOWN_CHARS = 64 * 1024
# An attachment preview (K439) parses 4x that: it renders only when someone
# opens that one file, never on a board or card load, and a 70 KB plan.md
# showed as plain text. Measured (K439): the worst 256 KiB ("![" repeated,
# linear here at ~13 us a character) 3.4 s, 512 KiB 7.3 s; a real 256 KiB
# document 0.07 s. 3.4 s holds one request slot, far from the 60 s worker
# timeout. Past this the preview shows the file as text, as before.
MAX_DOCUMENT_CHARS = 256 * 1024

# `attachment_path`: a lowercase UUID, then one percent-encoded segment that
# is not only dots (a browser would resolve `..` out of /files/).
ATTACHMENT_SRC = re.compile(
    r"/files/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/(?!\.+$)[^/?#\s\\]+"
)
# A profile image (K219.4, apps.agents avatar_path): a mention chip's mini
# avatar. Same server, and it answers only the reader's workspace.
AVATAR_SRC = re.compile(
    r"/avatars/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.webp"
)

# The modal's own headings are h2/h3, so a comment's or description's `#` starts below them.
HEADING_TAGS = {"h1": "h4", "h2": "h5"}
SMALLEST_HEADING = "h6"

NEW_TAB_NOTICE = '<span class="sr-only">(opens in new tab)</span>'

CHECKBOXES = {"[ ] ": False, "[x] ": True, "[X] ": True}

ALLOWED_TAGS = frozenset(
    {
        "p", "br", "h4", "h5", "h6", "strong", "em", "del", "ul", "ol", "li",
        "blockquote", "pre", "code", "a", "span", "hr", "input", "img",
        "div", "table", "thead", "tbody", "tr", "th", "td",
    }
)  # fmt: skip
ALLOWED_ATTRIBUTES = {
    "a": {"href"},
    "input": {"checked"},
    "ol": {"start"},
    "img": {"src", "alt", "loading"},
}

# GFM tables (K199). markdown-it aligns a column with `style`, which never
# passes the sanitizer: the alignment becomes one of these classes instead.
ALIGN_CLASSES = {
    "text-align:left": "md-align-left",
    "text-align:center": "md-align-center",
    "text-align:right": "md-align-right",
}
# A wide table scrolls inside this container, not the page; the tab stop
# lets a keyboard user scroll it too (WCAG 2.1.1). The renderer is the only
# source of a div (raw HTML is off), and the sanitizer forces these values.
TABLE_SCROLL = {"tabindex": "0", "role": "region", "aria-label": "Table"}
# A ```mermaid fence (K356): the renderer marks its pre with this class and
# keeps the text escaped, as any code; static/js/mermaid.js draws it in the
# browser. The server never builds diagram HTML.
MERMAID_CLASS = "md-mermaid"
TABLE_CLASSES = {
    "pre": {MERMAID_CLASS},
    "div": {"md-table"},
    "th": set(ALIGN_CLASSES.values()),
    "td": set(ALIGN_CLASSES.values()),
}

# A mention (K115) as written in the raw text. The label has no brackets, so
# it cannot hold a link or an image; the id is never 0 nor a long number.
MENTION = re.compile(
    r"@\[(?P<label>[^\[\]\n]+)\]\((?P<kind>agent|person):(?P<id>[1-9][0-9]{0,9})\)"
)
type MentionKind = Literal["agent", "person"]
# The agent colors (apps.agents AgentColor, pinned by test_rich_text.py): a
# chip paints `var(--agent-<color>)` through its class, never a style.
MENTION_COLORS = ("orange", "blue", "violet", "green", "indigo", "olive", "pink", "slate")
MENTION_CLASSES = {
    "mention",
    "mention-agent",
    "mention-person",
    "mention-me",
    "mention-archived",
    "mention-av",
    "mention-note",
    *(f"mention-c-{color}" for color in MENTION_COLORS),
}

# Syntax highlight (K365): a Pygments token becomes one of our own classes,
# the first match in this order (a sub-type before its parent); the rest is
# plain text. static/css/app.css paints them with the --code-* tokens, so the
# sanitizer lets through only these short names, never Pygments' own.
HIGHLIGHT_CLASSES: tuple[tuple[_TokenType, str], ...] = (
    (Comment, "hl-c"),
    (String, "hl-s"),
    (Number, "hl-n"),
    (Keyword.Constant, "hl-n"),
    (Keyword.Type, "hl-t"),
    (Keyword, "hl-k"),
    (Operator.Word, "hl-k"),
    (Name.Function, "hl-f"),
    (Name.Decorator, "hl-f"),
    (Name.Builtin, "hl-t"),
    (Name.Class, "hl-t"),
    (Name.Tag, "hl-p"),
    (Name.Attribute, "hl-p"),
    (Name.Variable, "hl-p"),
    (Operator, "hl-o"),
    (Punctuation, "hl-o"),
)
# A diff is coloured by line, by its first characters (the order matters:
# `+++` before `+`). Each line is a span whose background runs the width of
# the scroll (app.css).
DIFF_LINE_CLASSES = (
    ("+++", "hl-meta"),
    ("---", "hl-meta"),
    ("@@", "hl-hunk"),
    ("+", "hl-add"),
    ("-", "hl-del"),
)
DIFF_LINE = "hl-line"
# The languages we highlight, by the first word of the fence's info, in
# lower case: a closed list, never whatever Pygments knows (K365 review).
# Many of its lexers backtrack superlinearly, and this runs on every view
# of a card; each one here is timed on hostile input by core/test_rich_text.py
# (TestHighlightBudget), so adding a slow one fails there. A diff is coloured
# by our own line code, not by a lexer.
DIFF_LANGUAGES = frozenset({"diff", "udiff", "patch"})
# Pygments' cost grows faster than the text on hostile input (quadratic or
# worse), so a text highlights at most this many characters of code, fence
# after fence; a fence past what is left shows plain, as an unknown
# language does. At this size the slowest lexer here took under 100 ms on
# its worst input measured (TestHighlightBudget). A diff does not count:
# its line code is linear.
MAX_HIGHLIGHT_CHARS = 2000
HIGHLIGHT_LEXERS: dict[str, type[Lexer]] = {
    "python": PythonLexer,
    "py": PythonLexer,
    "javascript": JavascriptLexer,
    "js": JavascriptLexer,
    "typescript": TypeScriptLexer,
    "ts": TypeScriptLexer,
    "json": JsonLexer,
    "bash": BashLexer,
    "sh": BashLexer,
    "shell": BashLexer,
    "zsh": BashLexer,
    "sql": SqlLexer,
    "yaml": YamlLexer,
    "yml": YamlLexer,
    "html": HtmlLexer,
    "xml": XmlLexer,
    "css": CssLexer,
    "go": GoLexer,
    "rust": RustLexer,
    "rs": RustLexer,
    "java": JavaLexer,
    "kotlin": KotlinLexer,
    "kt": KotlinLexer,
    "c": CLexer,
    "cpp": CppLexer,
    "c++": CppLexer,
    "ruby": RubyLexer,
    "rb": RubyLexer,
    "php": PhpLexer,
    "swift": SwiftLexer,
    "toml": TOMLLexer,
    "dockerfile": DockerLexer,
    "ini": IniLexer,
    "lua": LuaLexer,
}
CODE_CLASSES = {
    *(name for _, name in HIGHLIGHT_CLASSES),
    *(name for _, name in DIFF_LINE_CLASSES),
    DIFF_LINE,
}

ALLOWED_CLASSES = {"span": {"sr-only", *MENTION_CLASSES, *CODE_CLASSES}, **TABLE_CLASSES}

# The description's clickable checklist (K34) adds a hit area around each box
# and names it by its text: only that mode allows these, and its boxes are
# not forced disabled. The other texts keep the K32 read-only boxes.
CHECKLIST_TAGS = ALLOWED_TAGS | {"label"}
CHECKLIST_ATTRIBUTES = {
    **ALLOWED_ATTRIBUTES,
    "input": {"checked", "disabled", "id", "data-index", "data-text", "aria-labelledby"},
    "span": {"id"},
}
CHECKLIST_CLASSES = {
    **TABLE_CLASSES,
    "span": {"sr-only", "check-text", *MENTION_CLASSES, *CODE_CLASSES},
    "li": {"check-item"},
    "label": {"check-hit"},
}

# A list item's own source line, up to its checkbox marker: any quote and
# list markers (`> `, `- `, `1. `, nested `* - `), then `[ ]`, `[x]` or `[X]`
# and a space. `mark` is the character between the brackets.
ITEM_LINE = re.compile(
    r"(?P<prefix>(?:[ \t]*(?:>|[-*+](?=[ \t])|\d{1,9}[.)](?=[ \t])))+[ \t]+)"
    r"\[(?P<mark>[ xX])\] (?P<text>.*)"
)


@dataclass(frozen=True)
class ChecklistItem:
    """One checklist item as the renderer shows it: `line` (0-based) and
    `column` locate the character between its brackets in the source, so a
    change rewrites only that character; `text` is the rest of the line,
    raw Markdown."""

    line: int
    column: int
    checked: bool
    text: str


@dataclass(frozen=True)
class MentionRef:
    """Who a mention points at: `@[Name](agent:12)` or `@[Name](person:3)`
    in the raw text (K115). The id is the truth; the name is only a label."""

    kind: MentionKind
    id: int


@dataclass(frozen=True)
class MentionChip:
    """A mentioned person or agent as the reader sees them now: the current
    name, an agent's color key, whether it is archived, whether the
    mention is of the reader and their image's path on this site (K219.4,
    "" for none)."""

    name: str
    color: str = ""
    archived: bool = False
    me: bool = False
    image_url: str = ""


type Mentions = Mapping[MentionRef, MentionChip]


def is_allowed_href(url: str) -> bool:
    """http(s) and mailto URLs, or a path on this site (`/b/1/`, never `//host`)."""
    parts = urlsplit(url)
    if parts.scheme:
        return parts.scheme.lower() in ALLOWED_SCHEMES
    return url.startswith("/") and not parts.netloc and "\\" not in url


def is_attachment_image_src(src: str) -> bool:
    """An attachment's own download path, `/files/<uuid>/<name>` as
    `attachment_path` writes it (K91): the only image source shown in place.
    Its server is this one and it answers only the attachment's workspace,
    so an image never tracks a reader nor shows another workspace's file."""
    return ATTACHMENT_SRC.fullmatch(src) is not None


def _map_headings(state: StateCore) -> None:
    for token in state.tokens:
        if token.type in ("heading_open", "heading_close"):
            token.tag = HEADING_TAGS.get(token.tag, SMALLEST_HEADING)


def _strikethrough_as_del(state: StateCore) -> None:
    # markdown-it-py emits <s>; <del> is the approved tag (and the semantic one).
    for token in state.tokens:
        for child in token.children or ():
            if child.type in ("s_open", "s_close"):
                child.tag = "del"


def _align_as_class(state: StateCore) -> None:
    for token in state.tokens:
        if token.type in ("th_open", "td_open") and "style" in token.attrs:
            token.attrSet("class", ALIGN_CLASSES[str(token.attrs.pop("style"))])


def _html(content: str) -> Token:
    # Built here, never parsed from user text (raw HTML is off).
    token = Token("html_inline", "", 0)
    token.content = content
    return token


def _checkbox(checked: bool) -> Token:
    return _html(f'<input type="checkbox"{" checked" if checked else ""} disabled> ')


def _located(item: Token, lines: list[str], checked: bool) -> ChecklistItem | None:
    """The item's marker on its own source line, or None when its text
    starts on a later line (`-` then `[ ] x` below): nothing to rewrite."""
    if item.map is None:
        return None
    line = item.map[0]
    match = ITEM_LINE.fullmatch(lines[line])
    if match is None or CHECKBOXES[f"[{match['mark']}] "] != checked:
        return None
    return ChecklistItem(line, match.end("prefix") + 1, checked, match["text"])


def _task_items(state: StateCore) -> Iterator[tuple[Token, Token, bool, ChecklistItem | None]]:
    """Each list item whose text starts with a checkbox marker, in document
    order: its open token, its inline token (marker removed), whether it is
    checked and where it is in the source. The one walk that both the renderer and
    `checklist_items` use, so the page and the server number items alike."""
    lines = state.src.split("\n")  # already normalized: \r\n and \r are \n
    tokens = state.tokens
    for index, token in enumerate(tokens[:-2]):
        if token.type != "list_item_open":
            continue
        inline = tokens[index + 2]
        children = inline.children or []
        if inline.type != "inline" or not children or children[0].type != "text":
            continue
        marker = children[0].content[:4]
        if marker in CHECKBOXES:
            children[0].content = children[0].content[4:]
            checked = CHECKBOXES[marker]
            yield token, inline, checked, _located(token, lines, checked)


def _clickable(item: Token, inline: Token, found: ChecklistItem, box_id: str, index: int) -> None:
    item.attrSet("class", "check-item")
    text_id = f"{box_id}-{index}-text"
    box = (
        f'<label class="check-hit"><input type="checkbox" id="{box_id}-{index}"'
        f' data-index="{index}" data-text="{escapeHtml(found.text)}"'
        f' aria-labelledby="{text_id}"{" checked" if found.checked else ""}></label>'
    )
    inline.children = [
        _html(box),
        _html(f'<span class="check-text" id="{text_id}">'),
        *(inline.children or []),
        _html("</span>"),
    ]


def _checklist_items(state: StateCore) -> None:
    box_id = state.env.get("checklist_id")
    located: list[ChecklistItem] = []
    for item, inline, checked, found in _task_items(state):
        if found is None or box_id is None:
            inline.children = [_checkbox(checked), *(inline.children or [])]
        else:
            _clickable(item, inline, found, box_id, len(located))
        if found is not None:
            located.append(found)
    # Read back by checklist_items, which parses without rendering.
    state.env["checklist_items"] = located


# A pasted URL with no Markdown around it (K130): only `http://`, `https://`
# and `www.`, never a bare domain (`arquivo.py` is not a link). The
# lookbehind keeps it from starting inside another word, path, e-mail or URL.
BARE_URL = re.compile(r"(?<![\w/@.:])(?:https?://|www\.)[^\s<>]+", re.IGNORECASE)
BARE_URL_PREFIX = re.compile(r"https?://|www\.", re.IGNORECASE)
# What ends the sentence, not the URL: `see https://symban.app.`
TRAILING_PUNCTUATION = ".,:;!?'\"*_~"


def _trim_bare_url(url: str) -> str:
    """`url` without the punctuation that follows it in prose; a closing
    parenthesis stays only when it closes one inside the URL (`x_(y)`).
    Counts once and slices once: a long run of `.)` stays linear."""
    unclosed = url.count(")") - url.count("(")
    end = len(url)
    while end:
        last = url[end - 1]
        if last == ")" and unclosed > 0:
            unclosed -= 1
        elif last not in TRAILING_PUNCTUATION:
            break
        end -= 1
    return url[:end]


def _text(content: str) -> Token:
    token = Token("text", "", 0)
    token.content = content
    return token


def _bare_url_href(state: StateCore, url: str) -> str | None:
    """The href for a trimmed match, or None when it is not a link: only its
    prefix was left, or the link policy (`is_allowed_href`) refuses it."""
    if BARE_URL_PREFIX.fullmatch(url):
        return None
    href = state.md.normalizeLink(f"https://{url}" if url[:4].lower() == "www." else url)
    return href if state.md.validateLink(href) else None


def _link(href: str, url: str) -> list[Token]:
    # The same tokens markdown-it's own linkify would emit.
    link_open = Token("link_open", "a", 1, markup="linkify", info="auto")
    link_open.attrSet("href", href)
    link_close = Token("link_close", "a", -1, markup="linkify", info="auto")
    return [link_open, _text(url), link_close]


def _linked_text(state: StateCore, token: Token) -> list[Token]:
    """A text token split around the bare URLs it holds."""
    parts: list[Token] = []
    done = 0
    for match in BARE_URL.finditer(token.content):
        url = _trim_bare_url(match.group())
        href = _bare_url_href(state, url)
        if href is None:
            continue
        if match.start() > done:
            parts.append(_text(token.content[done : match.start()]))
        parts.extend(_link(href, url))
        done = match.start() + len(url)
    if not parts:
        return [token]
    if done < len(token.content):
        parts.append(_text(token.content[done:]))
    return parts


def _bare_urls(state: StateCore) -> None:
    """Links the bare URLs of plain text. Code is another token type and text
    inside a Markdown link (depth > 0) is already a link, so neither changes.
    Runs after `checklist_items`, which reads the item text unsplit."""
    for block in state.tokens:
        if block.type != "inline" or not block.children:
            continue
        children: list[Token] = []
        depth = 0
        for child in block.children:
            depth += {"link_open": 1, "link_close": -1}.get(child.type, 0)
            if child.type == "text" and depth == 0:
                children.extend(_linked_text(state, child))
            else:
                children.append(child)
        block.children = children


def _mention(state: StateInline, silent: bool) -> bool:
    """`@[Name](agent:12)` as one `mention` token, only when the caller gave
    `mentions` (the names to show). Inline rules never see code, which is
    tokenized first, so a mention in code stays literal; inside a link's
    text it stays text of that link."""
    if state.src[state.pos] != "@" or state.linkLevel > 0 or "mentions" not in state.env:
        return False
    match = MENTION.match(state.src, state.pos, state.posMax)
    if match is None:
        return False
    if not silent:
        kind: MentionKind = "agent" if match["kind"] == "agent" else "person"
        token = state.push("mention", "", 0)
        token.meta = {"ref": MentionRef(kind, int(match["id"])), "label": match["label"]}
    state.pos = match.end()
    return True


def _mention_ref(token: Token) -> MentionRef:
    ref: MentionRef = token.meta["ref"]
    return ref


def _mention_text(token: Token, mentions: Mentions) -> str:
    """`@` and the current name, or the label when the ref resolves to
    nobody now (a person who left): never the raw id."""
    chip = mentions.get(_mention_ref(token))
    return f"@{token.meta['label'] if chip is None else chip.name}"


def _render_mention(
    renderer: RendererHTML,
    tokens: Sequence[Token],
    idx: int,
    options: OptionsDict,
    env: EnvType,
) -> str:
    """The chip, built here from the current name (escaped), never from the
    label typed in the text, with a mini avatar the CSS draws: round for
    a person, a square in the agent's color, holding their image if any."""
    token = tokens[idx]
    ref = _mention_ref(token)
    chip = env["mentions"].get(ref)
    if chip is None:
        return escapeHtml(_mention_text(token, env["mentions"]))
    classes = ["mention", f"mention-{ref.kind}"]
    if chip.color:
        classes.append(f"mention-c-{chip.color}")
    if chip.archived:
        classes.append("mention-archived")
    if chip.me:
        classes.append("mention-me")
    note = ' <span class="mention-note">(archived)</span>' if chip.archived else ""
    # K219.4: the image fills the mini avatar; the name follows, so alt="".
    image = f'<img src="{escapeHtml(chip.image_url)}" alt="">' if chip.image_url else ""
    return (
        f'<span class="{escapeHtml(" ".join(classes))}"><span class="mention-av">{image}</span>'
        f"{escapeHtml(chip.name)}{note}</span>"
    )


def _render_link_close(
    renderer: RendererHTML,
    tokens: Sequence[Token],
    idx: int,
    options: OptionsDict,
    env: EnvType,
) -> str:
    return f"{NEW_TAB_NOTICE}</a>"


def _render_table_open(
    renderer: RendererHTML,
    tokens: Sequence[Token],
    idx: int,
    options: OptionsDict,
    env: EnvType,
) -> str:
    return '<div class="md-table"><table>\n'


def _render_table_close(
    renderer: RendererHTML,
    tokens: Sequence[Token],
    idx: int,
    options: OptionsDict,
    env: EnvType,
) -> str:
    return "</table></div>\n"


def _render_image(
    renderer: RendererHTML,
    tokens: Sequence[Token],
    idx: int,
    options: OptionsDict,
    env: EnvType,
) -> str:
    """An attachment shows in place, as a link to the original; any other
    source the link policy allows is a link named by the alt (an outside
    image could track whoever reads the card); an empty one is its alt."""
    token = tokens[idx]
    src = str(token.attrGet("src") or "")
    alt = renderer.renderInlineAsText(token.children or [], options, env)
    if is_attachment_image_src(src):
        alt = alt or unquote(src.rsplit("/", 1)[1])
        image = f'<img src="{escapeHtml(src)}" alt="{escapeHtml(alt)}" loading="lazy">'
        return f'<a href="{escapeHtml(src)}">{image}{NEW_TAB_NOTICE}</a>'
    if src:
        return f'<a href="{escapeHtml(src)}">{escapeHtml(alt)}{NEW_TAB_NOTICE}</a>'
    return escapeHtml(alt)


def _is_mermaid(info: str) -> bool:
    words = info.split(maxsplit=1)
    return bool(words) and words[0].lower() == "mermaid"


def _language(info: str) -> str:
    """The fence's language: the first word of its info, in lower case."""
    words = info.split(maxsplit=1)
    return words[0].lower() if words else ""


def _token_class(kind: _TokenType) -> str | None:
    return next((name for parent, name in HIGHLIGHT_CLASSES if kind in parent), None)


def _spans(pieces: Iterable[tuple[str | None, str]]) -> str:
    """Escaped text, each run of pieces with the same class in one span."""
    html: list[str] = []
    for name, run in groupby(pieces, key=itemgetter(0)):
        text = escapeHtml("".join(value for _, value in run))
        html.append(f'<span class="{name}">{text}</span>' if name else text)
    return "".join(html)


def _diff_line(line: str) -> str:
    kind = next((name for prefix, name in DIFF_LINE_CLASSES if line.startswith(prefix)), None)
    classes = f"{DIFF_LINE} {kind}" if kind else DIFF_LINE
    return f'<span class="{classes}">{escapeHtml(line)}</span>'


def _highlighted(language: str, code: str, env: EnvType) -> str | None:
    """The code's highlighted HTML, or None when its language is not one
    we highlight or the text has used up MAX_HIGHLIGHT_CHARS."""
    if language in DIFF_LANGUAGES:
        return "".join(_diff_line(line) for line in code.splitlines(keepends=True))
    lexer = HIGHLIGHT_LEXERS.get(language)
    left = env.get("highlight_left", MAX_HIGHLIGHT_CHARS)
    if lexer is None or len(code) > left:
        return None
    env["highlight_left"] = left - len(code)
    tokens = lexer(stripnl=False, ensurenl=False).get_tokens(code)
    return _spans((_token_class(kind), value) for kind, value in tokens)


def _render_fence(
    renderer: RendererHTML,
    tokens: Sequence[Token],
    idx: int,
    options: OptionsDict,
    env: EnvType,
) -> str:
    """A fence as markdown-it renders it, but a mermaid one's pre carries
    MERMAID_CLASS and one in a language of HIGHLIGHT_LEXERS (or a diff)
    is highlighted (K365). The language class on code is dropped either way (nh3)."""
    token = tokens[idx]
    if _is_mermaid(token.info):
        return f'<pre class="{MERMAID_CLASS}"><code>{escapeHtml(token.content)}</code></pre>\n'
    html = _highlighted(_language(token.info), token.content, env)
    if html is None:
        return renderer.fence(tokens, idx, options, env)
    return f"<pre><code>{html}</code></pre>\n"


def _parser() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False, "breaks": True})
    md.enable(["strikethrough", "table"])
    md.validateLink = is_allowed_href  # type: ignore[method-assign]  # markdown-it's documented hook for link policy
    md.inline.ruler.before("link", "mention", _mention)
    md.core.ruler.push("map_headings", _map_headings)
    md.core.ruler.push("strikethrough_as_del", _strikethrough_as_del)
    md.core.ruler.push("align_as_class", _align_as_class)
    md.core.ruler.push("checklist_items", _checklist_items)
    md.core.ruler.push("bare_urls", _bare_urls)
    md.add_render_rule("mention", _render_mention)
    md.add_render_rule("link_close", _render_link_close)
    md.add_render_rule("image", _render_image)
    md.add_render_rule("table_open", _render_table_open)
    md.add_render_rule("table_close", _render_table_close)
    md.add_render_rule("fence", _render_fence)
    return md


_MARKDOWN = _parser()


def _keep_allowed_urls(tag: str, attribute: str, value: str) -> str | None:
    if tag == "a" and attribute == "href":
        return value if is_allowed_href(value) else None
    if tag == "img" and attribute == "src":
        allowed = is_attachment_image_src(value) or AVATAR_SRC.fullmatch(value) is not None
        return value if allowed else None
    return value


def _too_long(source: str, limit: int = MAX_MARKDOWN_CHARS) -> bool:
    """Whether `source` must stay away from the parser (MAX_MARKDOWN_CHARS,
    or MAX_DOCUMENT_CHARS for render_document)."""
    return len(source) > limit


def _plain_html(source: str) -> str:
    """`source` escaped, line breaks kept as the parser's `breaks` would."""
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return f"<p>{'<br>\n'.join(escapeHtml(line) for line in lines)}</p>"


def sanitize(html: str, *, checklist: bool = False) -> str:
    """Only `checklist` (the description's clickable boxes, K34) lets ids,
    the item data and the hit area through, and leaves boxes enabled."""
    box = {"type": "checkbox"} if checklist else {"type": "checkbox", "disabled": ""}
    attributes = CHECKLIST_ATTRIBUTES if checklist else ALLOWED_ATTRIBUTES
    classes = CHECKLIST_CLASSES if checklist else ALLOWED_CLASSES
    return nh3.clean(
        html,
        tags=set(CHECKLIST_TAGS if checklist else ALLOWED_TAGS),
        clean_content_tags={"script", "style"},
        attributes={tag: set(names) for tag, names in attributes.items()},
        attribute_filter=_keep_allowed_urls,
        allowed_classes={tag: set(names) for tag, names in classes.items()},
        set_tag_attribute_values={
            "a": {"target": "_blank"},
            "input": box,
            "img": {"loading": "lazy"},
            "div": TABLE_SCROLL,
        },
        link_rel="noopener noreferrer",
        url_schemes=set(ALLOWED_SCHEMES),
    )


def render_markdown(
    source: str, checklist_id: str | None = None, mentions: Mentions | None = None
) -> str:
    """Sanitized HTML for `source`; the caller marks it safe, nothing else.

    With `checklist_id`, the checklist boxes the server can locate
    (`checklist_items`) are enabled, with ids `<checklist_id>-<n>` and their
    index and raw text as data, for the task modal to post (K34). Without
    it, every box is read-only.

    With `mentions` (K115), each `@[Name](agent:12)` is a chip with the name
    the map gives now, or `@Name` as text when the map has no entry for it.
    Without it, a mention stays literal text.

    Longer than MAX_MARKDOWN_CHARS, `source` is not parsed: it shows whole
    as escaped text, with no formatting, chips or boxes."""
    if _too_long(source):
        return sanitize(_plain_html(source))
    env: EnvType = {}
    if checklist_id is not None:
        env["checklist_id"] = checklist_id
    if mentions is not None:
        env["mentions"] = mentions
    return sanitize(_MARKDOWN.render(source, env), checklist=checklist_id is not None)


def render_document(source: str) -> str:
    """render_markdown for an attachment preview (K439): parsed up to
    MAX_DOCUMENT_CHARS, not MAX_MARKDOWN_CHARS; no boxes, no mention chips.
    Longer, it shows whole as escaped text."""
    if _too_long(source, MAX_DOCUMENT_CHARS):
        return sanitize(_plain_html(source))
    return sanitize(_MARKDOWN.render(source, {}))


def parse_mentions(source: str) -> tuple[MentionRef, ...]:
    """The people and agents `source` mentions, each once, in the order
    they first appear. Read by the renderer's own parser, so a mention in
    code or in a link's text, which shows as text, is not one. A text
    too long to parse (MAX_MARKDOWN_CHARS) shows none, so it has none."""
    if _too_long(source):
        return ()
    found: dict[MentionRef, None] = {}
    for block in _MARKDOWN.parse(source, {"mentions": {}}):
        for token in block.children or ():
            if token.type == "mention":
                found[_mention_ref(token)] = None
    return tuple(found)


def checklist_items(source: str) -> list[ChecklistItem]:
    """The checklist items of `source` that a change can rewrite, in the
    order (and so with the index) the clickable renderer gives them. A
    text too long to parse (MAX_MARKDOWN_CHARS) shows no boxes: none."""
    if _too_long(source):
        return []
    env: EnvType = {}
    _MARKDOWN.parse(source, env)
    items: list[ChecklistItem] = env["checklist_items"]
    return items


# Inline tokens whose `content` is what a reader sees. The rest is markup
# (emphasis and link open/close), a line break, or our checkbox (html_inline:
# raw HTML is off, so it is never user text).
PLAIN_INLINE = frozenset({"text", "text_special", "code_inline"})
PLAIN_BLOCKS = frozenset({"fence", "code_block"})
LINE_BREAKS = frozenset({"softbreak", "hardbreak"})


def _inline_plain(tokens: Sequence[Token], mentions: Mentions) -> str:
    parts = []
    for token in tokens:
        if token.type in PLAIN_INLINE:
            parts.append(token.content)
        elif token.type == "mention":
            parts.append(_mention_text(token, mentions))
        elif token.type == "image":
            parts.append(_inline_plain(token.children or (), mentions))
        elif token.type in LINE_BREAKS:
            parts.append(" ")
    return "".join(parts)


def _block_plain(token: Token, mentions: Mentions) -> str:
    if token.type == "inline":
        return _inline_plain(token.children or (), mentions)
    return token.content if token.type in PLAIN_BLOCKS else ""


def markdown_to_plain(source: str, mentions: Mentions | None = None) -> str:
    """`source` as one line of plain text, for the clamped previews (card
    wait box, Waiting menu) where block HTML would not fit. Parsed by the
    same parser as render_markdown, so it reads the same words; it is text,
    not HTML: the template escapes it. With `mentions`, a mention reads `@`
    and the current name, as its chip does. Longer than MAX_MARKDOWN_CHARS,
    `source` is not parsed: its words, as typed."""
    if _too_long(source):
        return " ".join(source.split())
    env: EnvType = {} if mentions is None else {"mentions": mentions}
    blocks = (_block_plain(token, mentions or {}) for token in _MARKDOWN.parse(source, env))
    return " ".join(" ".join(blocks).split())
