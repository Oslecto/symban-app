"""A visitor's page view (K207, `landing_viewed`): which public page loads
count, and what of the request may reach Amplitude. Pure: no Django.

The owner, K207 (approval request 235, option A): no banner, legitimate
interest; Sec-GPC and DNT are the visitor's opt-out. What goes out is the
path, the referrer's host and the three utm values: no IP, no user agent,
no query string beyond the utm.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import UUID

UTM_KEYS = ("utm_source", "utm_medium", "utm_campaign")
UTM_MAX_LENGTH = 100
# A bot keeps no cookie, so each hit would be a new device, a new monthly
# tracked user on Amplitude's plan. A short list of what user agents of
# crawlers, link previews, uptime checks and scripts say about themselves.
BOT_MARKERS = (
    "bot",
    "crawl",
    "spider",
    "slurp",
    "preview",
    "headless",
    "curl",
    "wget",
    "python-requests",
    "go-http",
    "monitor",
)


@dataclass(frozen=True)
class PageVisit:
    """The parts of a GET to a public page the decision needs. `referer`
    and `query` are raw: only page_view_properties picks from them."""

    path: str
    signed_in: bool
    user_agent: str = ""
    referer: str = ""
    query: Mapping[str, str] = field(default_factory=dict)
    gpc: str = ""
    dnt: str = ""
    purpose: str = ""


def is_bot(user_agent: str) -> bool:
    """A blank user agent counts as a bot: no browser sends none."""
    agent = user_agent.strip().lower()
    return not agent or any(marker in agent for marker in BOT_MARKERS)


def is_trackable(visit: PageVisit) -> bool:
    """A page view counts for an anonymous browser that did not opt out
    (Sec-GPC: 1, DNT: 1) and actually opened the page (a prefetch or a
    prerender may never be seen)."""
    return not (
        visit.signed_in
        or opted_out(visit.gpc, visit.dnt)
        or is_bot(visit.user_agent)
        or "prefetch" in visit.purpose.lower()
    )


def opted_out(gpc: str, dnt: str) -> bool:
    """The browser's Sec-GPC or DNT header says 1: nothing about it is sent."""
    return gpc.strip() == "1" or dnt.strip() == "1"


def referrer_host(referer: str) -> str | None:
    """The host only: a referrer's path and query may name a person."""
    return urlsplit(referer.strip()).hostname or None


def utm_properties(query: Mapping[str, str]) -> dict[str, str]:
    """The utm values that came, trimmed and cut to UTM_MAX_LENGTH."""
    utm = {key: query.get(key, "").strip()[:UTM_MAX_LENGTH] for key in UTM_KEYS}
    return {key: value for key, value in utm.items() if value}


def page_view_properties(visit: PageVisit) -> dict[str, str]:
    properties = {"path": visit.path}
    host = referrer_host(visit.referer)
    if host:
        properties["referrer"] = host
    return properties | utm_properties(visit.query)


def device_id_from(cookie: str | None) -> str | None:
    """The device id a cookie holds, in the only form we issue and store:
    the canonical UUID (36 lower-case characters). UUID() also reads
    `urn:uuid:...`, `{...}`, upper case and no dashes; those become the
    canonical form, so a visit stays tied to its sign-up and nothing longer
    than 36 characters reaches the database or Amplitude. None for anything
    that is not a UUID: such a cookie is replaced, never sent."""
    if cookie is None:
        return None
    try:
        return str(UUID(cookie))
    except ValueError:
        return None
