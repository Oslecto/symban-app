from dataclasses import replace
from typing import Any

import pytest

from apps.boards.domain.board_build import (
    BoardBuild,
    FirstCard,
    announcement,
    build_key,
    build_steps,
    is_complete,
)

LABELS = ["Board created", "AI helpers added", "Rules written", "First card worked"]


BASE = BoardBuild(
    board_id=7, board_name="Sales", stages=("Lead", "Won"), helpers=(), rules=False, first_card=None
)
CARD = FirstCard(task_id=31, key="S-1", title="First lead")


# Any: each test changes a different field, with that field's own type.
def build(**changes: Any) -> BoardBuild:
    return replace(BASE, **changes)


@pytest.mark.unit
class TestBuildSteps:
    def test_without_a_board_nothing_is_done(self) -> None:
        steps = build_steps(None, seen=None)

        assert [(s.label, s.done, s.fresh) for s in steps] == [
            (label, False, False) for label in LABELS
        ]

    def test_each_step_follows_what_the_board_has(self) -> None:
        steps = build_steps(build(helpers=("Triage",), first_card=CARD), seen=None)

        assert [s.done for s in steps] == [True, True, False, True]

    def test_the_first_look_animates_nothing(self) -> None:
        steps = build_steps(build(helpers=("Triage",), rules=True), seen=None)

        assert [s.fresh for s in steps] == [False, False, False, False]

    def test_a_step_done_since_the_last_look_is_fresh(self) -> None:
        seen = build_key(build())

        steps = build_steps(build(helpers=("Triage",), rules=True), seen=seen)

        assert [s.fresh for s in steps] == [False, True, True, False]

    def test_an_unreadable_last_look_counts_as_nothing_seen(self) -> None:
        steps = build_steps(build(), seen="garbage")

        assert [s.fresh for s in steps] == [True, False, False, False]


@pytest.mark.unit
class TestBuildKey:
    def test_the_same_board_gives_the_same_key(self) -> None:
        assert build_key(build(helpers=("A",))) == build_key(build(helpers=("A",)))

    def test_a_renamed_first_card_changes_the_key(self) -> None:
        renamed = FirstCard(task_id=31, key="S-1", title="Renamed")

        assert build_key(build(first_card=renamed)) != build_key(build(first_card=CARD))

    @pytest.mark.parametrize(
        "change",
        [
            {"board_id": 8},
            {"board_name": "Hiring"},
            {"stages": ("Lead", "Lost", "Won")},
            {"helpers": ("Triage",)},
            {"rules": True},
            {"first_card": CARD},
            {"first_card": FirstCard(task_id=31, key="S-1", title="Renamed")},
        ],
    )
    def test_anything_the_list_shows_changes_the_key(self, change: dict[str, Any]) -> None:
        assert build_key(build(**change)) != build_key(build())

    def test_no_board_has_its_own_key(self) -> None:
        assert build_key(None) != build_key(build())


@pytest.mark.unit
class TestIsComplete:
    def test_complete_when_every_step_is_done(self) -> None:
        assert is_complete(build(helpers=("A",), rules=True, first_card=CARD)) is True

    @pytest.mark.parametrize("change", [{"helpers": ()}, {"rules": False}, {"first_card": None}])
    def test_not_complete_while_a_step_is_missing(self, change: dict[str, Any]) -> None:
        done = {"helpers": ("A",), "rules": True, "first_card": CARD}
        assert is_complete(build(**(done | change))) is False

    def test_not_complete_without_a_board(self) -> None:
        assert is_complete(None) is False


@pytest.mark.unit
class TestAnnouncement:
    def test_says_what_just_got_done_and_how_far_along(self) -> None:
        seen = build_key(build())

        text = announcement(build_steps(build(helpers=("A",), rules=True), seen=seen))

        assert text == "AI helpers added. Rules written. 3 of 4 done."

    def test_names_the_first_card_the_ai_worked(self) -> None:
        seen = build_key(build(helpers=("A",), rules=True))

        text = announcement(
            build_steps(build(helpers=("A",), rules=True, first_card=CARD), seen=seen)
        )

        assert text == "First card worked: S-1. 4 of 4 done."

    def test_says_nothing_when_nothing_new_got_done(self) -> None:
        assert announcement(build_steps(build(), seen=None)) == ""
