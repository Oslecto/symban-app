from collections.abc import Mapping

from django import template
from django.utils.safestring import SafeString, mark_safe

from core.rich_text import (
    NEW_TAB_NOTICE,
    Mentions,
    markdown_to_plain,
    render_document,
    render_markdown,
)

register = template.Library()


def _mentions(value: object) -> Mentions | None:
    """The names to show for mentions (K115), or None to leave them as
    typed. An empty map still means "show mentions": each one then reads
    `@Name`. A filter argument missing from the context raises, so a view
    that forgets the map fails loudly instead of showing raw tokens."""
    return value if isinstance(value, Mapping) else None


@register.filter(is_safe=False)
def markdown(source: str, mentions: object = None) -> SafeString:
    """`{{ text|markdown }}`: raw Markdown in, sanitized HTML out (core/rich_text.py).
    `{{ text|markdown:mentions }}` also shows each mention as a chip."""
    # Safe because render_markdown's last step is the nh3 sanitizer, and the
    # input is always re-parsed, even if it arrived already marked safe.
    return mark_safe(render_markdown(str(source), mentions=_mentions(mentions)))


@register.filter(is_safe=False)
def markdown_document(source: str) -> SafeString:
    """`{{ text|markdown_document }}`: an attached Markdown file (K439), which
    may be longer than a description before it shows as plain text."""
    # Safe for the same reason as `markdown`: the sanitizer runs last.
    return mark_safe(render_document(str(source)))


@register.simple_tag
def markdown_checklist(source: str, checklist_id: str, mentions: object = None) -> SafeString:
    """`{% markdown_checklist text "<id>" mentions %}`: like `markdown`, with
    the checklist boxes enabled and named `<id>-<n>` (the task description, K34)."""
    # Safe for the same reason as `markdown`: the sanitizer runs last.
    return mark_safe(
        render_markdown(str(source), checklist_id=checklist_id, mentions=_mentions(mentions))
    )


@register.filter
def markdown_plain(source: str, mentions: object = None) -> str:
    """`{{ text|markdown_plain }}`: raw Markdown in, one line of plain text out
    (core/rich_text.py), escaped by the template like any other text."""
    return markdown_to_plain(str(source), _mentions(mentions))


@register.simple_tag
def new_tab_notice() -> SafeString:
    """`{% new_tab_notice %}`: the screen-reader text of a link that opens in
    a new tab, the same one the Markdown links carry (K32)."""
    return mark_safe(NEW_TAB_NOTICE)  # a constant of ours, no user input
