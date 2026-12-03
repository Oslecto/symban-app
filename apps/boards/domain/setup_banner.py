"""The board's "finish setting up" banner (K320): shown to everyone in a
workspace until an agent first writes on a card, and where its button
takes the person back into the onboarding assistant (K189). Pure.

The rule reads the timeline (an agent's entry on a card), not the
analytics milestone: the screen must not depend on telemetry, and a
workspace whose agents wrote before the milestone existed would see the
banner by mistake (Design decision 3 on K320).
"""

from dataclasses import dataclass
from enum import StrEnum


class SetupStage(StrEnum):
    # No AI can reach the workspace yet: connect one.
    CONNECT = "connect"
    # An AI is connected (an access key or an OAuth connection) and has not
    # written a card yet: send it the message.
    TALK = "talk"
    # The first agent write landed while the page was open: the green note
    # with the card's link, until the person closes it or leaves.
    DONE = "done"


@dataclass(frozen=True)
class FirstWrite:
    """The workspace's first agent entry on a card: its timeline id and
    the card it is on."""

    activity_id: int
    task_id: int
    board_id: int
    key: str


@dataclass(frozen=True)
class SetupBanner:
    stage: SetupStage
    first_card: FirstWrite | None = None


def setup_banner(
    first: FirstWrite | None, *, connected: bool, since: int | None
) -> SetupBanner | None:
    """What the board shows. `since` is the timeline cursor the open page
    last saw (its live poll's), None on a full page load: a first write
    after it happened while the page was open and becomes the done note;
    one the page already saw shows nothing."""
    if first is None:
        return SetupBanner(SetupStage.TALK if connected else SetupStage.CONNECT)
    if since is not None and first.activity_id > since:
        return SetupBanner(SetupStage.DONE, first_card=first)
    return None


def with_setup_news(announcement: str, banner: SetupBanner | None) -> str:
    """The board poll's live announcement (K39) with the done note's news
    after it: one text for #board-status, so neither overwrites the
    other."""
    if banner is None or banner.first_card is None:
        return announcement
    news = f"Your AI wrote its first card: {banner.first_card.key}."
    return f"{announcement} {news}" if announcement else news


def resume_step(stage: SetupStage, app: str | None) -> str:
    """The assistant's step the banner's button opens: the message when
    connected, else connecting the app already picked, else picking one
    (connect needs the app)."""
    if stage is SetupStage.TALK:
        return "talk"
    return "connect" if app else "app"
