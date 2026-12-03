"""Test helper for the "beta" mark under the logo (K255), shared by the view
tests of every header that carries it: the site, the board, base.html and the
account page."""

import re

BETA = '<span class="brand-beta">beta</span>'


def brand_block(html: str) -> str:
    """The header's brand block: the logo link and the mark, nothing else."""
    blocks = re.findall(r'<div class="brand brand-\w+">.*?</div>', html, flags=re.S)
    assert len(blocks) == 1, blocks
    return blocks[0]


def assert_beta_beside_the_logo_link(html: str, kind: str) -> None:
    """The "beta" mark sits right after the logo link closes: its sibling, so it
    is not clickable and the link's aria-label does not hide it. It stays out of
    the <title> and the meta tags, which name the product, not its stage."""
    block = brand_block(html)
    assert block.startswith(f'<div class="brand brand-{kind}">'), block
    # One link, then the mark, then the block ends: never inside the link.
    assert re.fullmatch(
        rf'<div class="brand brand-{kind}">\s*<a [^>]*>(?:(?!</?a[ >]).)*</a>\s*{BETA}\s*</div>',
        block,
        flags=re.S,
    ), block
    assert html.count(BETA) == 1
    head = html.split("</head>", 1)[0].lower()
    title = re.findall(r"<title>(.*?)</title>", head, flags=re.S)
    assert len(title) == 1 and "beta" not in title[0], title
    # The site's descriptions say "Free while in beta" (K244); the name stays "Symban".
    assert "symban beta" not in head and "brand-beta" not in head
