import pytest
from django.template import Context, Template
from django.utils.safestring import mark_safe

from core.rich_text import MentionChip, MentionRef

pytestmark = pytest.mark.unit


def render(template: str, **context: object) -> str:
    return Template("{% load rich_text %}" + template).render(Context(context))


def test_renders_markdown_as_html() -> None:
    assert render("{{ text|markdown }}", text="**Ship** it") == (
        "<p><strong>Ship</strong> it</p>\n"
    )


def test_typed_html_is_escaped_once_not_twice() -> None:
    html = render("{{ text|markdown }}", text='<img src=x onerror="alert(1)"> & co')

    assert html == '<p>&lt;img src=x onerror="alert(1)"&gt; &amp; co</p>\n'


def test_input_already_marked_safe_is_still_parsed_and_sanitized() -> None:
    html = render("{{ text|markdown }}", text=mark_safe("<script>alert(1)</script>"))

    assert html == "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>\n"


def test_plain_preview_is_escaped_text() -> None:
    html = render("{{ text|markdown_plain }}", text="**Send** <b>it</b>?")

    assert html == "Send &lt;b&gt;it&lt;/b&gt;?"


def test_checklist_tag_enables_the_boxes_under_the_given_id() -> None:
    html = render('{% markdown_checklist text "desc" %}', text="- [ ] <b>ship</b>")

    assert 'id="desc-0"' in html and "disabled" not in html
    assert 'data-text="&lt;b&gt;ship&lt;/b&gt;"' in html
    assert "<b>" not in html


MENTIONS = {MentionRef("agent", 1): MentionChip("Design", color="orange")}
CHIP = '<span class="mention mention-agent mention-c-orange"><span class="mention-av"></span>Design</span>'


def test_markdown_shows_chips_from_the_mentions_it_is_given() -> None:
    html = render("{{ text|markdown:mentions }}", text="@[Old](agent:1)", mentions=MENTIONS)

    assert html == f"<p>{CHIP}</p>\n"


def test_an_unresolved_mention_is_its_label_even_when_nothing_resolved() -> None:
    html = render("{{ text|markdown:mentions }}", text="@[Gone](agent:9)", mentions={})

    assert html == "<p>@Gone</p>\n"


def test_without_mentions_a_mention_stays_literal() -> None:
    assert render("{{ text|markdown }}", text="@[Dev](agent:1)") == "<p>@[Dev](agent:1)</p>\n"
    assert render("{{ text|markdown:None }}", text="@[Dev](agent:1)") == (
        "<p>@[Dev](agent:1)</p>\n"
    )


def test_checklist_tag_shows_chips_too() -> None:
    html = render(
        '{% markdown_checklist text "desc" mentions %}',
        text="- [ ] @[Old](agent:1)",
        mentions=MENTIONS,
    )

    assert CHIP in html and 'id="desc-0"' in html


def test_plain_preview_reads_the_current_name() -> None:
    html = render(
        "{{ text|markdown_plain:mentions }}", text="Ask @[Old](agent:1)", mentions=MENTIONS
    )

    assert html == "Ask @Design"


def test_the_plain_filter_keeps_boxes_read_only() -> None:
    assert "disabled" in render("{{ text|markdown }}", text="- [ ] ship")


def test_new_tab_notice_is_the_k32_screen_reader_text() -> None:
    assert render("{% new_tab_notice %}") == '<span class="sr-only">(opens in new tab)</span>'
