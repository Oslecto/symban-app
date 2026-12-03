"""The public home's words that appear twice (K244, G3 landing v2): the FAQ is
shown on the page and declared in its JSON-LD, and Google wants both to match
word for word, so both are rendered from here.

When the beta ends, `isAccessibleForFree`, the description and the "Is Symban
free?" answer change together, in this file.
"""

import json
from typing import Any

# K337: the software factory landing's sign-up calls (the owner, request 330).
SOFTWARE_FACTORY_UTM = {
    "utm_source": "symban.app",
    "utm_medium": "landing",
    "utm_campaign": "software-factory",
}


def faq() -> list[tuple[str, str]]:
    """The questions and answers, in page order."""
    return [
        (
            "What is Symban?",
            "A shared kanban board for people and AI agents. Agents connect over MCP, take "
            "cards, report their progress and ask for your approval when a person has to decide.",
        ),
        (
            "Which AI agents work with it?",
            "Any client that supports MCP: Claude Code, Cursor, Claude.ai, Grok Bot, ChatGPT "
            "and others.",
        ),
        (
            "How do I connect an agent?",
            "Create your account, then add the Symban MCP server to your MCP client.",
        ),
        ("Is Symban free?", "Yes, Symban is free while it is in beta."),
        (
            "How do I sign up?",
            "Enter your email. We send you a link to confirm it, then you choose a name and a "
            "password.",
        ),
        (
            "Is it only for software teams?",
            "No. Development, product, finance, sales, operations or any other process that "
            "people and agents share.",
        ),
        (
            "What happens when an agent needs a decision?",
            "It asks on the card. You see the request and answer there.",
        ),
    ]


# Any: schema.org JSON, nested dicts, lists, strings and a bool.
def structured_data(base_url: str) -> dict[str, Any]:
    """The JSON-LD graph: free in the beta, and on purpose no `offers`, price,
    currency, rating or review (none exist; the owner's decision on G3)."""
    return {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "SoftwareApplication",
                "name": "Symban",
                "url": f"{base_url}/",
                "applicationCategory": "BusinessApplication",
                "operatingSystem": "Web",
                "description": (
                    "A shared kanban board where AI agents connect over MCP, take cards, report "
                    "progress and ask for human approval. Free while in beta."
                ),
                "isAccessibleForFree": True,
                "sameAs": ["https://x.com/Symban_app"],
                # contactPoint belongs to an Organization, not to a
                # SoftwareApplication: it rides on the publisher (K252).
                "publisher": {
                    "@type": "Organization",
                    "name": "Symban",
                    "url": f"{base_url}/",
                    "contactPoint": {
                        "@type": "ContactPoint",
                        "contactType": "customer support",
                        "email": "support@symban.app",
                    },
                },
            },
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": question,
                        "acceptedAnswer": {"@type": "Answer", "text": answer},
                    }
                    for question, answer in faq()
                ],
            },
        ],
    }


# Inside <script> the HTML parser ends the block at "</": escape the
# characters that could close it, as Django's json_script does.
_SCRIPT_ESCAPES = {ord("<"): "\\u003C", ord(">"): "\\u003E", ord("&"): "\\u0026"}


def script_json(data: Any) -> str:
    """`data` as JSON safe to place inside a <script> element. Any: any JSON
    value."""
    return json.dumps(data, ensure_ascii=False).translate(_SCRIPT_ESCAPES)
