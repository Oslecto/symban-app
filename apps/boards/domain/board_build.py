"""The live list of the onboarding (K189.2): what the AI has built so far,
read from the board, never simulated.

"Keeps running" (in the Design's prototype) is left out: nothing tells
today whether a routine checks the board (K172), and the list only shows
what the server knows.
"""

import hashlib
from dataclasses import dataclass

STEP_LABELS = ("Board created", "AI helpers added", "Rules written", "First card worked")


@dataclass(frozen=True)
class FirstCard:
    """The card of the board's first agent entry (K320): the one the list
    links to under "First card worked"."""

    task_id: int
    key: str
    title: str


@dataclass(frozen=True)
class BoardBuild:
    """The board the AI is building: its stages (columns), its AI helpers
    (agent names), whether it has a playbook and the first card an agent
    wrote on, None until one did."""

    board_id: int
    board_name: str
    stages: tuple[str, ...]
    helpers: tuple[str, ...]
    rules: bool
    first_card: FirstCard | None


@dataclass(frozen=True)
class BuildStep:
    """One line of the list. `fresh` = done since the page last looked:
    its check animates and `news` is announced."""

    label: str
    done: bool
    fresh: bool
    news: str


def _flags(build: BoardBuild | None) -> tuple[bool, ...]:
    if build is None:
        return (False,) * len(STEP_LABELS)
    return (True, bool(build.helpers), build.rules, build.first_card is not None)


def build_key(build: BoardBuild | None) -> str:
    """What the page saw, sent back on its next check: the same key means
    nothing to redraw. One digit per step (read back by build_steps), then a
    digest of the names the list shows, which the AI may still change."""
    flags = "".join("1" if done else "0" for done in _flags(build))
    shown = (
        ""
        if build is None
        else repr((build.board_id, build.board_name, build.stages, build.helpers, build.first_card))
    )
    return f"{flags}.{hashlib.sha256(shown.encode()).hexdigest()[:12]}"


def _news(build: BoardBuild | None) -> tuple[str, ...]:
    """What each step says when it gets done: the first card by its key,
    the card the list links to."""
    card = None if build is None else build.first_card
    worked = STEP_LABELS[-1] if card is None else f"{STEP_LABELS[-1]}: {card.key}"
    return (*STEP_LABELS[:-1], worked)


def build_steps(build: BoardBuild | None, seen: str | None) -> tuple[BuildStep, ...]:
    """The list's lines. `seen` is the build_key the page last showed; None
    on the page's first load, where nothing animates."""
    flags = _flags(build)
    seen_flags = (seen or "")[: len(STEP_LABELS)]
    return tuple(
        BuildStep(
            label=label,
            done=done,
            fresh=seen is not None and done and seen_flags[i : i + 1] != "1",
            news=news,
        )
        for i, (label, done, news) in enumerate(zip(STEP_LABELS, flags, _news(build), strict=True))
    )


def is_complete(build: BoardBuild | None) -> bool:
    """Every step done: the page stops checking."""
    return all(_flags(build))


def announcement(steps: tuple[BuildStep, ...]) -> str:
    """What a screen reader hears after a check: only what just got done,
    so an unchanged list stays quiet."""
    fresh = [f"{step.news}." for step in steps if step.fresh]
    if not fresh:
        return ""
    done = sum(step.done for step in steps)
    return " ".join([*fresh, f"{done} of {len(steps)} done."])
