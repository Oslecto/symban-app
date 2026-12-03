from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from apps.agents.domain.actors import Actor
from apps.tasks.domain.cards import (
    CardAssignee,
    TaskCard,
    WaitingRequest,
    agent_assignee,
    next_stall,
    person_assignee,
    unassigned,
    with_activity,
)
from apps.tasks.domain.dependencies import Dependency
from apps.tasks.domain.statuses import AgentStatus, StatusVia, ViaKind
from apps.tasks.domain.subtasks import Subtask, SubtaskState
from apps.tasks.domain.tags import TagData
from apps.workspaces.domain.entities import Person

ANA = person_assignee(Person(id=1, display_name="Ana Example", initials="AE", color="#0369a1"))
BRUNO = person_assignee(Person(id=2, display_name="Bruno Test", initials="BT", color="#4338ca"))
CARLA = person_assignee(Person(id=3, display_name="Carla Demo", initials="CD", color="#7c3aed"))
SDR = agent_assignee(7, "sdr Agent", "orange", AgentStatus.WORKING)
CODER = agent_assignee(8, "Code Agent", "blue", AgentStatus.NONE)
RITA = StatusVia(ViaKind.PERSON, "Rita Moraes")


def card(*assignees: CardAssignee) -> TaskCard:
    return TaskCard(id=1, column_id=1, title="Call Acme", assignees=assignees)


@pytest.mark.unit
class TestAssignees:
    def test_a_person_is_a_gray_avatar_with_no_status(self) -> None:
        assert (
            CardAssignee(
                actor=Actor.person(1),
                name="Ana Example",
                initials="AE",
                is_agent=False,
                color="",
                status=AgentStatus.NONE,
            )
            == ANA
        )

    def test_an_agent_shows_its_first_letter_in_its_color(self) -> None:
        assert (
            CardAssignee(
                actor=Actor.agent(7),
                name="sdr Agent",
                initials="S",
                is_agent=True,
                color="orange",
                status=AgentStatus.WORKING,
            )
            == SDR
        )

    def test_an_image_travels_with_a_person_and_an_agent(self) -> None:
        # K219.4: the avatar partial shows the image instead of the initials.
        photo = UUID("00000000-0000-4000-8000-000000000001")
        person = Person(id=1, display_name="Ana Example", initials="AE", color="#0369a1")

        assert person_assignee(person, image_id=photo).image_id == photo
        assert agent_assignee(7, "Design", "violet", AgentStatus.NONE, image_id=photo).image_id == (
            photo
        )
        assert (ANA.image_id, SDR.image_id) == (None, None)

    @pytest.mark.parametrize(
        ("status", "tip"),
        [
            (AgentStatus.WORKING, "Design · Working"),
            (AgentStatus.ERROR, "Design · Error"),
            (AgentStatus.STOPPED, "Design"),
            (AgentStatus.NONE, "Design"),
        ],
    )
    def test_the_tooltip_names_the_assignee_with_its_signal(
        self, status: AgentStatus, tip: str
    ) -> None:
        # K219.4 (.who-tip): "Design · Working", as on the prototype.
        assert agent_assignee(9, "Design", "violet", status).tip == tip
        assert ANA.tip == "Ana Example"

    def test_key_is_kind_and_id_as_the_card_marks_it(self) -> None:
        assert (ANA.key, SDR.key) == ("person:1", "agent:7")

    def test_a_stalled_agent_tooltip_says_how_long_it_has_been_quiet(self) -> None:
        quiet = replace(SDR, idle=timedelta(minutes=34))

        assert quiet.tip == "sdr Agent · No activity for 34 min"

    @pytest.mark.parametrize(
        ("status", "idle", "via_line"),
        [
            (AgentStatus.WORKING, None, "via Rita Moraes"),
            (AgentStatus.WORKING, timedelta(minutes=34), "via Rita Moraes"),
            (AgentStatus.ERROR, None, "via Rita Moraes"),
            (AgentStatus.STOPPED, None, ""),
            (AgentStatus.NONE, None, ""),
        ],
    )
    def test_says_whose_connection_only_with_a_signal(
        self, status: AgentStatus, idle: timedelta | None, via_line: str
    ) -> None:
        # K240.2 (approval #221, decision 2): working, stalled and error.
        agent = replace(agent_assignee(9, "Dev", "orange", status, via=RITA), idle=idle)

        assert agent.via_line == via_line

    def test_says_nothing_without_a_connection(self) -> None:
        assert SDR.via_line == ""
        assert ANA.via_line == ""

    def test_screen_readers_hear_whose_connection(self) -> None:
        working = agent_assignee(9, "Dev", "orange", AgentStatus.WORKING, via=RITA)
        quiet = replace(working, idle=timedelta(minutes=34))
        stopped = agent_assignee(9, "Dev", "orange", AgentStatus.STOPPED, via=RITA)

        assert working.described == "Dev (working, via Rita Moraes)"
        assert quiet.described == "Dev (working, no activity for 34 min, via Rita Moraes)"
        assert stopped.described == "Dev"


@pytest.mark.unit
class TestTaskCard:
    def test_tag_names_follow_board_order(self) -> None:
        labeled = TaskCard(
            1,
            1,
            "Drag",
            tags=(TagData(2, "P1", "orange"), TagData(4, "Android", "green")),
        )

        assert labeled.tag_names == "P1, Android"
        assert TaskCard(1, 1, "Typo").tag_names == ""

    def test_shows_at_most_three_avatars_then_the_rest_as_a_count(self) -> None:
        many = card(SDR, ANA, BRUNO, CARLA)

        assert (many.avatars, many.hidden_count) == ((SDR, ANA, BRUNO), 1)
        assert (card(ANA, BRUNO).avatars, card(ANA, BRUNO).hidden_count) == ((ANA, BRUNO), 0)

    @pytest.mark.parametrize(
        ("assignees", "label"),
        [((), ""), ((ANA,), "Ana Example"), ((SDR, ANA), "2 assignees")],
    )
    def test_labels_one_assignee_by_name_and_several_by_count(
        self, assignees: tuple[CardAssignee, ...], label: str
    ) -> None:
        assert card(*assignees).assignee_label == label

    def test_names_every_assignee_for_screen_readers_with_working_and_error(self) -> None:
        stopped = agent_assignee(9, "Ops Agent", "green", AgentStatus.STOPPED)
        broken = agent_assignee(10, "Bot", "red", AgentStatus.ERROR)

        assert (
            card(ANA, SDR, CODER, stopped, broken).assignee_names
            == "Ana Example, sdr Agent (working), Code Agent, Ops Agent, Bot (error)"
        )

    @pytest.mark.parametrize(
        ("status", "signal"),
        [
            (AgentStatus.WORKING, AgentStatus.WORKING),
            (AgentStatus.ERROR, AgentStatus.ERROR),
            (AgentStatus.STOPPED, None),
            (AgentStatus.NONE, None),
        ],
    )
    def test_only_working_and_error_show_a_signal(
        self, status: AgentStatus, signal: AgentStatus | None
    ) -> None:
        assert agent_assignee(9, "Ops Agent", "green", status).signal == signal

    def test_has_error_when_any_agent_reports_one(self) -> None:
        broken = agent_assignee(10, "Bot", "red", AgentStatus.ERROR)

        assert card(ANA, SDR, CODER, ANA, broken).has_error is True
        assert card(ANA, SDR, CODER).has_error is False

    def test_hidden_tip_lists_the_assignees_behind_the_count_one_per_line(self) -> None:
        # K219.4: the "+N" bubble's tooltip.
        assert card(SDR, ANA, BRUNO, CARLA, CODER).hidden_tip == "Carla Demo\nCode Agent"
        assert card(SDR, ANA).hidden_tip == ""

    def test_hidden_tip_via_lines_up_with_the_hidden_tips(self) -> None:
        # K240.2: one line per hidden assignee, blank where it has no "via",
        # so the who-tip pairs each with its tip line.
        dev = agent_assignee(9, "Dev", "orange", AgentStatus.WORKING, via=RITA)

        assert card(SDR, ANA, BRUNO, CARLA, dev).hidden_tip_via == "\nvia Rita Moraes"
        assert card(SDR, ANA, BRUNO, CARLA, CODER).hidden_tip_via == ""

    def test_hidden_bubble_takes_the_strongest_hidden_signal(self) -> None:
        stopped = agent_assignee(9, "Ops Agent", "green", AgentStatus.STOPPED)
        broken = agent_assignee(10, "Bot", "red", AgentStatus.ERROR)
        shown = (ANA, BRUNO, CARLA)

        assert card(*shown, stopped, SDR, broken).hidden_signal == "error"
        assert card(*shown, stopped, SDR).hidden_signal == "working"
        assert card(*shown, stopped, CODER).hidden_signal is None
        # A shown agent's signal is on its own avatar, not on the bubble.
        assert card(broken, SDR, CARLA, stopped).hidden_signal is None


@pytest.mark.unit
class TestUnassigned:
    def test_keeps_only_candidates_not_on_the_card(self) -> None:
        # Same agent id as SDR, so only the actor decides, not the status.
        idle_sdr = agent_assignee(7, "sdr Agent", "orange", AgentStatus.NONE)

        assert unassigned([ANA, BRUNO, idle_sdr, CODER], card(SDR, ANA)) == [BRUNO, CODER]

    def test_a_person_and_an_agent_with_the_same_id_are_different(self) -> None:
        agent_one = agent_assignee(1, "One", "blue", AgentStatus.NONE)

        assert unassigned([agent_one], card(ANA)) == [agent_one]


def _sub(task_id: int, *, done: bool = False) -> Subtask:
    return Subtask(task_id, f"K54.{task_id}", f"K54.{task_id}", 1, "Doing", False, False, done)


@pytest.mark.unit
class TestSubtaskCard:
    def test_a_subtask_in_the_last_column_is_folded_into_its_parent(self) -> None:
        assert TaskCard(1, 3, "K54.1", parent_id=9, done=True, parent_on_board=True).folded is True
        assert (
            TaskCard(1, 3, "K54.1", parent_id=9, done=False, parent_on_board=True).folded is False
        )
        assert TaskCard(1, 3, "Lone", done=True).folded is False

    def test_a_done_subtask_whose_parent_is_off_the_board_stays_a_card(self) -> None:
        # K60: folding into an archived parent would hide an active task.
        assert (
            TaskCard(1, 3, "K54.1", parent_id=9, done=True, parent_on_board=False).folded is False
        )

    def test_a_subtask_shows_its_parents_key_and_title(self) -> None:
        old = TaskCard(1, 2, "A", parent_id=9, parent_key="K54", parent_title="K54 — Subtasks")
        new = TaskCard(1, 2, "A", parent_id=9, parent_key="K72", parent_title="Server keys")

        assert (old.parent_chip, new.parent_chip) == ("K54 · Subtasks", "K72 · Server keys")
        assert TaskCard(1, 2, "Lone").parent_chip == ""

    def test_the_title_shows_without_the_cards_own_key(self) -> None:
        assert TaskCard(1, 2, "K66 — List changes", key="K66").display_title == "List changes"
        assert TaskCard(1, 2, "Server keys", key="K72").display_title == "Server keys"

    def test_a_parent_with_every_subtask_done_offers_the_move_unless_done_itself(self) -> None:
        subtasks = (_sub(1, done=True), _sub(2, done=True))

        assert TaskCard(9, 1, "K54", subtasks=subtasks).all_subtasks_done is True
        assert TaskCard(9, 3, "K54", subtasks=subtasks, done=True).all_subtasks_done is False
        assert (
            TaskCard(9, 1, "K54", subtasks=(_sub(1, done=True), _sub(2))).all_subtasks_done is False
        )
        assert TaskCard(9, 1, "K54").all_subtasks_done is False

    def test_a_parent_reads_its_progress_bar_list_and_sentence(self) -> None:
        parent = TaskCard(9, 1, "K54", subtasks=(_sub(1, done=True), _sub(2)))

        assert parent.progress_bar.segments == (SubtaskState.DONE, SubtaskState.PENDING)
        assert [s.id for s in parent.subtask_list.rows] == [2, 1]
        assert parent.progress_text == "Subtasks: 1 of 2 done."
        assert TaskCard(1, 1, "Lone").progress_text == ""

    def test_show_all_names_the_parent_by_its_key(self) -> None:
        subtasks = tuple(_sub(n) for n in range(7))

        assert TaskCard(9, 1, "Import", subtasks=subtasks, key="K70").show_all_label == (
            "Show all 7 subtasks of K70"
        )


NOW = datetime(2026, 11, 6, 14, 39, tzinfo=UTC)
QUIET = NOW - timedelta(minutes=34)


@pytest.mark.unit
class TestWithActivity:
    """K70: a working agent on a task quiet for more than 30 min."""

    def test_a_quiet_task_with_a_working_agent_marks_that_agent(self) -> None:
        assignees, idle = with_activity((SDR, CODER, ANA), QUIET, NOW)

        assert idle == timedelta(minutes=34)
        assert assignees == (replace(SDR, idle=timedelta(minutes=34)), CODER, ANA)
        assert [a.signal for a in assignees] == ["stalled", None, None]

    def test_a_recent_task_changes_nothing(self) -> None:
        recent = NOW - timedelta(minutes=29)

        assert with_activity((SDR, ANA), recent, NOW) == ((SDR, ANA), None)

    def test_without_a_working_agent_changes_nothing(self) -> None:
        assert with_activity((CODER, ANA), QUIET, NOW) == ((CODER, ANA), None)


def stalled_card(waiting: WaitingRequest | None = None) -> TaskCard:
    assignees, idle = with_activity((SDR,), QUIET, NOW)
    return replace(card(*assignees), last_activity_at=QUIET, idle=idle, waiting=waiting)


@pytest.mark.unit
class TestStalledCard:
    def test_shows_the_badge(self) -> None:
        stalled = stalled_card()

        assert (stalled.stalled, stalled.stalled_label) == (True, "No activity for 34 min")

    def test_a_card_waiting_on_a_person_has_no_badge_but_stays_stalled(self) -> None:
        waiting = WaitingRequest(
            id=1, question="Go?", action_label="Approve", agent_id=7, agent_name="sdr Agent"
        )

        stalled = stalled_card(waiting=waiting)

        assert (stalled.stalled, stalled.stalled_label) == (True, "")

    def test_a_card_that_is_not_stalled_has_no_badge(self) -> None:
        quiet = card(SDR)

        assert (quiet.stalled, quiet.stalled_label) == (False, "")

    def test_screen_readers_hear_how_long_it_has_been_quiet(self) -> None:
        assert stalled_card().assignee_names == "sdr Agent (working, no activity for 34 min)"

    def test_a_hidden_stalled_agent_puts_the_stalled_signal_on_the_bubble(self) -> None:
        assignees, _ = with_activity((ANA, BRUNO, CARLA, SDR), QUIET, NOW)

        assert card(*assignees).hidden_signal == "stalled"


@pytest.mark.unit
class TestNoReplyBadge:
    """K346: a card waiting for an agent's reply over 2 h wears the stalled
    card's amber badge, in its own words."""

    def test_shows_how_long_it_waited(self) -> None:
        waited = replace(card(SDR), unanswered=timedelta(hours=2, minutes=40))

        assert waited.badge_label == "No agent reply for 2 h 40 min"

    def test_a_stalled_card_keeps_its_own_words(self) -> None:
        stalled = replace(stalled_card(), unanswered=timedelta(hours=3))

        assert stalled.badge_label == "No activity for 34 min"

    def test_a_card_neither_stalled_nor_waiting_has_none(self) -> None:
        assert card(SDR).badge_label == ""


@pytest.mark.unit
class TestNextStall:
    """K70: when the open board must ask again, since time alone stalls a card."""

    def test_the_first_working_card_to_cross_the_limit(self) -> None:
        later = replace(card(SDR), last_activity_at=NOW - timedelta(minutes=5))
        sooner = replace(card(SDR), last_activity_at=NOW - timedelta(minutes=20))

        assert next_stall([later, sooner]) == NOW + timedelta(minutes=10)

    def test_ignores_stalled_cards_cards_without_a_working_agent_and_no_timeline(self) -> None:
        idle = replace(card(CODER, ANA), last_activity_at=NOW)
        empty = card(SDR)

        assert next_stall([stalled_card(), idle, empty]) is None


T0 = datetime(2026, 11, 7, 10, 0, tzinfo=UTC)


def agent(agent_id: int, status: AgentStatus, *, archived: bool = False) -> CardAssignee:
    return agent_assignee(agent_id, f"Agent {agent_id}", "blue", status, T0, archived=archived)


@pytest.mark.unit
class TestWorkingLabel:
    """K124: the card says "working" in words, next to the assignee, while an
    agent works on it and the card is not stalled (approval #47, option c)."""

    def test_shows_while_an_agent_works(self) -> None:
        working = card(ANA, agent(1, AgentStatus.STOPPED), agent(2, AgentStatus.WORKING))

        assert working.working is True

    def test_no_working_agent_shows_nothing(self) -> None:
        idle = card(
            ANA,
            agent(1, AgentStatus.NONE),
            agent(2, AgentStatus.STOPPED),
            agent(3, AgentStatus.ERROR),
        )

        assert idle.working is False

    def test_a_stalled_card_shows_its_idle_badge_instead(self) -> None:
        assignees, idle = with_activity(
            (agent(1, AgentStatus.WORKING),), T0, T0 + timedelta(hours=2)
        )

        assert idle is not None
        assert card(*assignees).working is False

    def test_an_archived_agent_never_shows_it(self) -> None:
        gone = agent(1, AgentStatus.WORKING, archived=True)

        assert card(gone).working is False
        assert card(gone, agent(2, AgentStatus.WORKING)).working is True

    def test_people_never_show_it(self) -> None:
        assert card(ANA, BRUNO).working is False


@pytest.mark.unit
class TestDependencyChip:
    """K212.3: the card's chip, from what it depends on."""

    WAITING = Dependency(2, "K230", "Build", 5, "Doing", done=False)

    def test_a_card_blocked_by_a_dependency_names_it(self) -> None:
        blocked = TaskCard(id=1, column_id=1, title="Ship", depends_on=(self.WAITING,))

        assert blocked.blocked_by == ("K230",)
        assert blocked.dependency_notice is not None
        assert blocked.dependency_notice.chip == "Blocked by K230"

    def test_a_done_card_shows_no_chip_but_still_reports_the_block(self) -> None:
        done = TaskCard(id=1, column_id=9, title="Ship", done=True, depends_on=(self.WAITING,))

        assert (done.dependency_notice, done.blocked_by) == (None, ("K230",))
