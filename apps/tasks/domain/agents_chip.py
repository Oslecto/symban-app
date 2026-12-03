"""The board's agents chip (K180, Design v2 approved in request 161): the
words the top bar shows for `unattended` (domain/unattended.py), next to
'Waiting on you'. Since K336 it is always there: while agents attend the
board it names their last run (`last_agent_activity_at`). Since K346
(Design v2, request 336) it speaks of the board's agents only, so a card
waiting for an agent never colours it: the popover lists those cards in a
secondary line. Presentation only: the rule and its MCP twin are
get_board_summary's (ADR-001)."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from apps.tasks.domain.board_summaries import BoardSummary
from apps.tasks.domain.unattended import Unattended

MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)

IDLE_BODY = "Start your agents and they pick up the cards in their stages, or give them new ones."
KEEP_RUNNING_BODY = "Keep it running sets up a routine so your agents keep picking up cards."
OFF_BODY = (
    "Agents haven't worked on this board yet. Send one message to your AI "
    "and it schedules a routine that works the cards for you."
)


@dataclass(frozen=True)
class ChipCard:
    task_id: int
    key: str


@dataclass(frozen=True)
class AgentsChip:
    """`state`: active (agents attend the board), idle, or off (no agent
    ever wrote on the board). `dismiss_key` names the episode, "idle:" +
    `since`: a dismissed chip turns neutral until it changes. An active
    chip has nothing to dismiss: no key, no `dismiss` button. `waiting`
    and `cards` are the popover's secondary line, the cards waiting for an
    agent (K346); "" and () without any, and always when off."""

    state: str
    dismiss_key: str
    label: str
    heading: str
    body: str
    dismiss: str
    waiting: str = ""
    cards: tuple[ChipCard, ...] = ()


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _coarse(elapsed: timedelta) -> str:
    """ "2 d" or "7 h": the biggest whole unit. Never under an hour: the
    rule waits 6 h before it calls the board idle."""
    if elapsed >= DAY:
        return f"{elapsed // DAY} d"
    return f"{elapsed // HOUR} h"


def _words(elapsed: timedelta) -> str:
    if elapsed >= DAY:
        return _plural(elapsed // DAY, "day")
    return _plural(elapsed // HOUR, "hour")


def _ran(elapsed: timedelta) -> str:
    """When agents last ran: "just now" under a minute, then minutes, then
    hours (the rule calls the board idle after 6 h)."""
    if elapsed < MINUTE:
        return "just now"
    span = f"{elapsed // MINUTE} min" if elapsed < HOUR else f"{elapsed // HOUR} h"
    return f"{span} ago"


def _dismiss_key(found: Unattended) -> str:
    """ "idle:" + since, as a dismiss was stored before K346 too."""
    return f"idle:{found.since.isoformat()}"


def _active(elapsed: timedelta) -> AgentsChip:
    ago = _ran(elapsed)
    last = "worked" if elapsed < MINUTE else "last worked"
    return AgentsChip(
        state="active",
        dismiss_key="",
        label=f"Agents ran {ago}",
        heading="Agents are running",
        body=f"An agent {last} on this board {ago}. {KEEP_RUNNING_BODY}",
        dismiss="",
    )


def _idle(found: Unattended, elapsed: timedelta) -> AgentsChip:
    return AgentsChip(
        state="idle",
        dismiss_key=_dismiss_key(found),
        label=f"No update · {_coarse(elapsed)}",
        heading=f"No agent has worked here for {_words(elapsed)}",
        body=IDLE_BODY,
        dismiss="Dismiss",
    )


def _off(found: Unattended) -> AgentsChip:
    return AgentsChip(
        state="off",
        dismiss_key=_dismiss_key(found),
        label="Agents off",
        heading="Turn on your agents",
        body=OFF_BODY,
        dismiss="Later",
    )


def _with_waiting(chip: AgentsChip, summary: BoardSummary) -> AgentsChip:
    """The popover's secondary line: "2 cards waiting for an agent:" and
    their keys, counting those the summary left out too."""
    waits = summary.waiting_for_agent
    if not waits:
        return chip
    count = len(waits) + summary.waiting_for_agent_more
    return replace(
        chip,
        waiting=f"{_plural(count, 'card')} waiting for an agent:",
        cards=tuple(ChipCard(wait.task_id, wait.key) for wait in waits),
    )


def agents_chip(summary: BoardSummary, now: datetime) -> AgentsChip | None:
    """The chip for the board's summary, decided only by the board's last
    agent entry (K346). None only for a summary the rule never makes:
    attended, yet no agent ever ran."""
    found = summary.unattended
    last = summary.last_agent_activity_at
    if found is None:
        return None if last is None else _with_waiting(_active(now - last), summary)
    if last is None:
        return _off(found)
    return _with_waiting(_idle(found, now - found.since), summary)


def _next_tick(since: datetime, now: datetime, unit: timedelta) -> datetime:
    return since + ((now - since) // unit + 1) * unit


def _label_changes_at(found: Unattended, now: datetime) -> datetime:
    """When an idle chip's count of time next changes: hours, then days
    from a day on."""
    return _next_tick(found.since, now, DAY if now - found.since >= DAY else HOUR)


def _last_run_changes_at(last: datetime, now: datetime) -> datetime:
    """An active chip counts minutes in the first hour, hours after."""
    return _next_tick(last, now, MINUTE if now - last < HOUR else HOUR)


def refresh_at(summary: BoardSummary, now: datetime) -> datetime | None:
    """When the open board should ask again with no write to tell it:
    the rule's next crossing, or sooner the chip's words."""
    found = summary.unattended
    last = summary.last_agent_activity_at
    times = [summary.changes_at]
    if found is None and last is not None:
        times.append(_last_run_changes_at(last, now))
    elif found is not None and last is not None:
        times.append(_label_changes_at(found, now))
    return min((at for at in times if at is not None), default=None)
