"""The legal pages (K245): the Terms of Service and the Privacy Policy.

Their text is the Markdown the owner approved (K245, request 238), kept word for
word in core/templates/core/legal/<page>.md: only "Last updated" is filled
in. core/test_views.py checks each file against the approved text's sha256,
so a change to the wording has to be a deliberate change to that test too.
"""

from functools import cache
from pathlib import Path

from django.utils.safestring import SafeString, mark_safe
from markdown_it import MarkdownIt

SOURCES = Path(__file__).parent / "templates" / "core" / "legal"

# The page title, also the h1 of its text.
TITLES = {"terms": "Terms of Service", "privacy": "Privacy Policy"}


@cache
def page_html(page: str) -> SafeString:
    """The page's text as HTML, rendered once per process."""
    source = (SOURCES / f"{page}.md").read_text(encoding="utf-8")
    # Safe: the source is a file in the repository, not user input, and
    # raw HTML is off anyway.
    return mark_safe(MarkdownIt("commonmark", {"html": False}).render(source))
