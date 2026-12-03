"""What a task card shows (v6 prototype, issue #14): pure rules, so the board
template only lays them out."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from apps.agents.domain.actors import Actor
from apps.tasks.domain.approvals import ApprovalOption
from apps.tasks.domain.dependencies import (
    Dependency,
    DependencyNotice,
    dependency_notice,
    waiting_keys,
)
from apps.tasks.domain.field_chips import FieldChip
from apps.tasks.domain.keys import display_title
from apps.tasks.domain.stalled import STALLED_AFTER, idle_label, is_stalled, no_reply_label
from apps.tasks.domain.statuses import AgentStatus, StatusVia
from apps.tasks.domain.subtasks import (
    CardList,
    Progress,
    ProgressBar,
    Subtask,
    card_list,
    offers_move_to_done,
    progress,
    progress_bar,
    progress_sentence,
)
from apps.tasks.domain.tags import TagData
from apps.workspaces.domain.entities import Person

# More assignees than this collapse into a "+N" bubble.
MAX_AVATARS = 3

# What the card signals on an agent's avatar (K49), strongest first.
# "stopped" and "none" change no decision, so the card shows nothing for them;
# the timeline still records them. "stalled" is "working" with a quiet
# timeline (K70): a hollow dot that does not pulse.
STALLED = "stalled"
SIGNALS = (AgentStatus.ERROR.value, STALLED, AgentStatus.WORKING.value)


@dataclass(frozen=True)
class CardAssignee:
    """One assignee as the card draws it. `color` is the agent's color; a
    person's avatar is neutral gray on the card (v6), so theirs is empty.
    `actor` is who to unassign."""

    actor: Actor
    name: str
    initials: str
    is_agent: bool
    color: str
    status: AgentStatus
    # K70: when the agent's status last changed (assignment counts); None
    # for a person.
    status_since: datetime | None = None
    # K109: an archived agent stays on done tasks, as a record.
    archived: bool = False
    # K70: how long the task has been quiet, set only on a working agent of
    # a stalled task.
    idle: timedelta | None = None
    # K219.4: the profile image (avatars/<image_id>.webp), None for initials.
    image_id: UUID | None = None
    # K240: whose connection the agent's current status came through.
    via: StatusVia | None = None

    @property
    def key(self) -> str:
        """ "agent:7", as the card marks the avatar for tasks/motion.js."""
        return f"{self.actor.kind}:{self.actor.id}"

    @property
    def tip(self) -> str:
        """The card's tooltip line (K219.4, .who-tip), where the name is not
        written next to the avatar: "Design · Working", "Design · No
        activity for 34 min", or just the name without a signal."""
        if self.idle is not None:
            return f"{self.name} · {idle_label(self.idle)}"
        return f"{self.name} · {self.signal.capitalize()}" if self.signal else self.name

    @property
    def via_line(self) -> str:
        """Whose connection the status came through (K240.2), the who-tip's
        lighter second line: only with a signal (working, stalled, error),
        "" otherwise or without one."""
        return self.via.label if self.via is not None and self.signal else ""

    @property
    def signal(self) -> str | None:
        if self.idle is not None:
            return STALLED
        return self.status.value if self.status.value in SIGNALS else None

    @property
    def described(self) -> str:
        """The name, with the signal a screen reader cannot see: "Design
        (working)", "Design (working, no activity for 34 min)", and whose
        connection runs it (K240.2): "Dev (working, via Rita Moraes)"."""
        via = f", {self.via_line}" if self.via_line else ""
        if self.idle is not None:
            return f"{self.name} (working, {idle_label(self.idle).lower()}{via})"
        return f"{self.name} ({self.signal}{via})" if self.signal else self.name


@dataclass(frozen=True)
class WaitingRequest:
    """The task's open approval request (#22), as the wait box shows it. A
    task has at most one (K1.2), so a card has at most one wait box."""

    id: int
    question: str
    action_label: str
    agent_id: int
    agent_name: str
    # K269: the options to choose from, the first recommended; empty for
    # a plain approve/reply request.
    options: tuple[ApprovalOption, ...] = ()
    multiple: bool = False
    # K413: the one person asked, while they can still answer it (an
    # active person of the workspace who opens the board); None = anyone.
    to: Person | None = None
    # K413 (D4): the name of the person asked who no longer could answer
    # it (`to` is None then, so anyone can); "" otherwise.
    lost_to: str = ""

    def asks(self, person_id: int | None) -> bool:
        """Whether it asked this person: their "Asked you"."""
        return self.to is not None and self.to.id == person_id

    def asks_someone_else(self, person_id: int | None) -> bool:
        """Whether it asked another person (K413, D2/D3): then it is not
        "Waiting on you" for this one, who can still answer it."""
        return self.to is not None and self.to.id != person_id


@dataclass(frozen=True)
class TaskCard:
    id: int
    column_id: int
    title: str
    assignees: tuple[CardAssignee, ...] = ()
    # 'Waiting on you' is this being set, never an agent status (K1.3).
    waiting: WaitingRequest | None = None
    # K54: a subtask's parent; a parent's subtasks, archived ones too.
    parent_id: int | None = None
    subtasks: tuple[Subtask, ...] = ()
    parent_title: str = ""
    # In the board's last column (Pronto), and that column, which "Move to
    # <column>" names once every subtask is done.
    done: bool = False
    done_column_id: int = 0
    done_column_name: str = ""
    # K60: the parent is on the board (not archived), so it can show this
    # card's place inside it.
    parent_on_board: bool = False
    # K68: the card's key ("K72"), given by the server, and its parent's.
    key: str = ""
    parent_key: str = ""
    # K70: the newest timeline entry's time (None without any), and how
    # long the task has been quiet when it is stalled (else None).
    last_activity_at: datetime | None = None
    idle: timedelta | None = None
    # K85.3: the files attached to it (removed ones not counted), for the
    # card's paperclip.
    attachment_count: int = 0
    # K158: labels in board order. Empty when the card has none.
    tags: tuple[TagData, ...] = ()
    # K212.3: what it depends on, in the order added, for its chip.
    depends_on: tuple[Dependency, ...] = ()
    # K257.4: its filled "on card" fields, at most 3, in field order.
    chips: tuple[FieldChip, ...] = ()
    # K346: how long it has waited for an agent's reply, once over 2 h
    # (unattended.unanswered_for), else None.
    unanswered: timedelta | None = None

    @property
    def blocked_by(self) -> tuple[str, ...]:
        return waiting_keys(self.depends_on)

    @property
    def dependency_notice(self) -> DependencyNotice | None:
        """The chip: none in the last column, where the card is done."""
        return dependency_notice(self.depends_on, done=self.done)

    @property
    def stalled(self) -> bool:
        return self.idle is not None

    @property
    def stalled_label(self) -> str:
        """The card's amber badge, "No activity for 34 min". Not on a card
        waiting on a person: the one stuck there is the human, and two
        amber warnings with different causes would confuse (K70)."""
        if self.idle is None or self.waiting is not None:
            return ""
        return idle_label(self.idle)

    @property
    def badge_label(self) -> str:
        """The card's amber badge: "No activity for 34 min" when stalled,
        else "No agent reply for 2 h 40 min" when it waits for an agent's
        reply (K346), else nothing."""
        if self.stalled_label or self.unanswered is None:
            return self.stalled_label
        return no_reply_label(self.unanswered)

    @property
    def display_title(self) -> str:
        return display_title(self.key, self.title)

    @property
    def progress(self) -> Progress | None:
        return progress(self.subtasks)

    @property
    def folded(self) -> bool:
        """A done subtask leaves the last column and shows only inside its
        parent (K54, proposal B), as long as that parent is on the board:
        under an archived one it would vanish while active (K60)."""
        return self.parent_id is not None and self.done and self.parent_on_board

    @property
    def parent_chip(self) -> str:
        """On a subtask: "K54 · Subtasks", the parent's key and title."""
        if self.parent_id is None:
            return ""
        return f"{self.parent_key} · {display_title(self.parent_key, self.parent_title)}"

    @property
    def all_subtasks_done(self) -> bool:
        """Offer "Move to Pronto": every live subtask done, the parent not."""
        return offers_move_to_done(self.progress, done=self.done)

    @property
    def progress_bar(self) -> ProgressBar:
        return progress_bar(self.subtasks)

    @property
    def subtask_list(self) -> CardList:
        return card_list(self.subtasks)

    @property
    def show_all_label(self) -> str:
        return f"Show all {self.subtask_list.total} subtasks of {self.key}"

    @property
    def progress_text(self) -> str:
        current = self.progress
        return progress_sentence(current) if current else ""

    @property
    def avatars(self) -> tuple[CardAssignee, ...]:
        return self.assignees[:MAX_AVATARS]

    @property
    def hidden_count(self) -> int:
        return max(0, len(self.assignees) - MAX_AVATARS)

    @property
    def assignee_label(self) -> str:
        """One assignee by name, several by count, none as nothing."""
        if len(self.assignees) == 1:
            return self.assignees[0].name
        return f"{len(self.assignees)} assignees" if self.assignees else ""

    @property
    def assignee_names(self) -> str:
        return ", ".join(assignee.described for assignee in self.assignees)

    @property
    def tag_names(self) -> str:
        """Board order, for the card's accessible name: "P1, Android"."""
        return ", ".join(tag.name for tag in self.tags)

    @property
    def working(self) -> bool:
        """The card says "working" in words, like "Error" (K124): an active
        agent works on it and the card is not stalled, where the idle badge
        speaks instead. An archived agent cannot work any more."""
        return any(a.signal == AgentStatus.WORKING for a in self._active_agents)

    @property
    def _active_agents(self) -> list[CardAssignee]:
        return [a for a in self.assignees if a.is_agent and not a.archived]

    @property
    def has_error(self) -> bool:
        """An error asks for action, so the card also says it in words."""
        return any(assignee.signal == AgentStatus.ERROR for assignee in self.assignees)

    @property
    def hidden_tip(self) -> str:
        """The "+N" bubble's tooltip: the tips of the assignees it hides,
        one per line."""
        return "\n".join(assignee.tip for assignee in self.assignees[MAX_AVATARS:])

    @property
    def hidden_tip_via(self) -> str:
        """The "via" lines of the assignees the "+N" bubble hides (K240.2),
        one per hidden_tip line, blank where there is none; "" when none
        has one."""
        hidden = [assignee.via_line for assignee in self.assignees[MAX_AVATARS:]]
        return "\n".join(hidden) if any(hidden) else ""

    @property
    def hidden_signal(self) -> str | None:
        """The "+N" bubble carries the strongest signal of the assignees it
        hides, so an agent that is not drawn is not silent either. Avatars keep
        their order: sorting them by status would make them jump."""
        hidden = {assignee.signal for assignee in self.assignees[MAX_AVATARS:]}
        return next((signal for signal in SIGNALS if signal in hidden), None)


def person_assignee(person: Person, image_id: UUID | None = None) -> CardAssignee:
    return CardAssignee(
        actor=Actor.person(person.id),
        name=person.display_name,
        initials=person.initials,
        is_agent=False,
        color="",
        status=AgentStatus.NONE,
        image_id=image_id,
    )


def agent_assignee(
    agent_id: int,
    name: str,
    color: str,
    status: AgentStatus,
    status_since: datetime | None = None,
    *,
    archived: bool = False,
    image_id: UUID | None = None,
    via: StatusVia | None = None,
) -> CardAssignee:
    # One letter, as in v6 ("SDR Agent" -> "S"): the square shape and the
    # color already say "agent", and one letter fits the 20px avatar.
    return CardAssignee(
        actor=Actor.agent(agent_id),
        name=name,
        initials=name[:1].upper(),
        is_agent=True,
        color=color,
        status=status,
        status_since=status_since,
        archived=archived,
        image_id=image_id,
        via=via,
    )


def with_activity(
    assignees: tuple[CardAssignee, ...], last_activity_at: datetime | None, now: datetime
) -> tuple[tuple[CardAssignee, ...], timedelta | None]:
    """The assignees as a stalled task shows them (K70), and how long the
    task has been quiet; unchanged and None when it is not stalled."""
    statuses = (assignee.status for assignee in assignees)
    if last_activity_at is None or not is_stalled(statuses, last_activity_at, now):
        return assignees, None
    idle = now - last_activity_at
    marked = tuple(
        replace(assignee, idle=idle) if assignee.status is AgentStatus.WORKING else assignee
        for assignee in assignees
    )
    return marked, idle


def next_stall(cards: Iterable[TaskCard]) -> datetime | None:
    """When the first card that is not stalled yet becomes stalled if
    nothing happens on it: no write marks that moment, so the open board
    asks for news then (K70). None when no card has a working agent."""
    return min(
        (
            card.last_activity_at + STALLED_AFTER
            for card in cards
            if card.last_activity_at is not None
            and not card.stalled
            and any(a.status is AgentStatus.WORKING for a in card.assignees)
        ),
        default=None,
    )


def unassigned(candidates: Iterable[CardAssignee], card: TaskCard) -> list[CardAssignee]:
    """The candidates not yet on the card, compared by actor (a person and an
    agent may share an id), in the candidates' order."""
    taken = {assignee.actor for assignee in card.assignees}
    return [candidate for candidate in candidates if candidate.actor not in taken]
