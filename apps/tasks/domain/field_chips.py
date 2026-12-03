"""The card fields a board card shows on its face (K257.4): up to three
chips, one per filled "on card" field, in the board's field order. Pure
rules, so the card template only lays them out.

The day a date chip measures against is the caller's `today`: the use
case passes the server's local date (settings.TIME_ZONE), the same day
the timeline's dates are written in."""

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlsplit

from apps.boards.domain.card_fields import MAX_ON_CARD, FieldSpec, FieldType

# A date this close (or closer) turns the chip amber; past it, red.
SOON_DAYS = 2

# A select's options cycle through these label colors, in option order,
# so the same option keeps its color on every card (Design, K257 option A).
OPTION_COLORS = ("green", "amber", "red", "blue", "teal", "violet")

# A code review link reads as its number, the way its site writes it:
# (hosts, path, label). The host must match exactly, so a look-alike path
# on another host (evil.com/github.com/...) stays a plain link. GitLab is
# gitlab.com only: a self-hosted GitLab is not known by its host.
_REVIEW_LINKS = (
    (("github.com", "www.github.com"), re.compile(r"^/[^/]+/[^/]+/pull/(\d+)(?:/|$)"), "PR #{}"),
    (
        ("gitlab.com", "www.gitlab.com"),
        re.compile(r"^/[^/]+(?:/[^/]+)+/-/merge_requests/(\d+)(?:/|$)"),
        "MR !{}",
    ),
)
# "Estimate (days)" -> "Estimate": the unit note does not fit the chip.
# redos: allow a field name is at most 40 characters (card_fields.NAME_MAX_LENGTH).
_UNIT_NOTE = re.compile(r"\s*\(.*\)\s*$")


@dataclass(frozen=True)
class FieldChip:
    """One chip. `text` is what it shows, `spoken` what a screen reader
    hears in the card's title link: a plain chip is hidden from it, and the
    link covers the card, so a chip has no tooltip of its own. `tone` is
    "soon" (amber) or "overdue" (red) on a date; `color` the label color of
    a select. `url` is set only on a url field's http(s) value: the card
    draws that chip as a link that opens it in a new tab (K270)."""

    key: str
    kind: str
    text: str
    spoken: str
    tone: str = ""
    color: str = ""
    url: str = ""


def day_label(day: date, today: date) -> str:
    """ "Nov 28", with the year only when it is not this year's."""
    label = f"{day:%b} {day.day}"
    return label if day.year == today.year else f"{label}, {day.year}"


def _relative(days: int) -> str:
    if days < 0:
        late = -days
        return f"overdue by {late} day{'s' if late != 1 else ''}"
    if days == 0:
        return "due today"
    if days == 1:
        return "due tomorrow"
    return f"due in {days} days"


def _tone(days: int) -> str:
    if days < 0:
        return "overdue"
    return "soon" if days <= SOON_DAYS else ""


def date_chip(spec: FieldSpec, stored: str, today: date) -> FieldChip:
    day = date.fromisoformat(stored)
    days = (day - today).days
    relative = _relative(days)
    return FieldChip(
        key=spec.key,
        kind="date",
        text=day_label(day, today),
        spoken=f"{spec.name} {relative}, {day_label(day, today)}",
        tone=_tone(days),
    )


def _review_label(host: str, path: str) -> str:
    """ "PR #331" or "MR !42" for a code review link, else ""."""
    for hosts, pattern, label in _REVIEW_LINKS:
        found = pattern.match(path) if host in hosts else None
        if found:
            return label.format(found.group(1))
    return ""


def url_chip(spec: FieldSpec, stored: str) -> FieldChip:
    """A GitHub pull request reads "PR #331", a GitLab merge request
    "MR !42"; any other link, its host. field_values only stores http(s)
    links; the scheme is checked again because the url lands in an href,
    where javascript: would run."""
    parts = urlsplit(stored)
    linkable = parts.scheme in ("http", "https") and bool(parts.netloc)
    host = parts.hostname or stored
    review = _review_label(host, parts.path)
    text = review or host
    return FieldChip(
        key=spec.key,
        kind="pr" if review else "link",
        text=text,
        spoken=f"{spec.name} {text}",
        url=stored if linkable else "",
    )


def _select_chip(spec: FieldSpec, stored: str) -> FieldChip:
    index = spec.options.index(stored) if stored in spec.options else 0
    return FieldChip(
        key=spec.key,
        kind="select",
        text=stored,
        spoken=f"{spec.name} {stored}",
        color=OPTION_COLORS[index % len(OPTION_COLORS)],
    )


def _number_chip(spec: FieldSpec, stored: str) -> FieldChip:
    text = f"{_UNIT_NOTE.sub('', spec.name)} {stored}"
    return FieldChip(key=spec.key, kind="number", text=text, spoken=text)


def _text_chip(spec: FieldSpec, stored: str) -> FieldChip:
    return FieldChip(
        key=spec.key,
        kind="text",
        text=stored,
        spoken=f"{spec.name} {stored}",
    )


_CHIPS: dict[FieldType, Callable[[FieldSpec, str], FieldChip]] = {
    FieldType.TEXT: _text_chip,
    FieldType.URL: url_chip,
    FieldType.SELECT: _select_chip,
    FieldType.NUMBER: _number_chip,
}


def card_chips(values: Iterable[tuple[FieldSpec, str]], today: date) -> tuple[FieldChip, ...]:
    """The chips of a card's filled values, given in the board's field
    order: only "on card" fields, at most MAX_ON_CARD. A long text never
    shows on the card (card_fields refuses it on_card)."""
    chips = []
    for spec, stored in values:
        if not spec.on_card or spec.type is FieldType.LONG_TEXT:
            continue
        if spec.type is FieldType.DATE:
            chips.append(date_chip(spec, stored, today))
        else:
            chips.append(_CHIPS[spec.type](spec, stored))
    return tuple(chips[:MAX_ON_CARD])


def face_state(fields: Sequence[FieldSpec], today: date) -> tuple[object, ...]:
    """What the board's chips depend on besides the values, for the
    board's live version (K38): the fields shown on the card and, only
    while one of them is a date, the local day, so the open board redraws
    its date chips when the day turns."""
    shown = tuple(field for field in fields if field.on_card)
    dated = any(field.type is FieldType.DATE for field in shown)
    return (shown, today.isoformat() if dated else "")
