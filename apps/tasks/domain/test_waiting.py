from datetime import UTC, datetime

import pytest

from apps.tasks.domain.cards import WaitingRequest
from apps.tasks.domain.waiting import BoardWaiting, WaitingOnYou, WaitingTask
from apps.workspaces.domain.entities import Person

ANA = Person(id=7, display_name="Ana Souza", initials="AS", color="#0369a1")


def _waiting(board_id: int, task_id: int, to: Person | None = None) -> WaitingTask:
    request = WaitingRequest(
        id=task_id * 10, question="Go?", action_label="Approve", agent_id=1, agent_name="SDR", to=to
    )
    return WaitingTask(
        board_id=board_id,
        board_name=f"B{board_id}",
        task_id=task_id,
        task_key=f"K{task_id}",
        task_title="T",
        request=request,
        asked_at=datetime(2026, 11, 6, tzinfo=UTC),
    )


@pytest.mark.unit
class TestWaitingOnYou:
    def test_counts_tasks(self) -> None:
        assert WaitingOnYou((_waiting(1, 1), _waiting(1, 2), _waiting(2, 3))).count == 3

    def test_nothing_waiting_counts_zero(self) -> None:
        assert WaitingOnYou(()).count == 0

    def test_counts_per_board(self) -> None:
        waiting = WaitingOnYou((_waiting(1, 1), _waiting(2, 2), _waiting(1, 3)))

        assert waiting.count_by_board == {1: 2, 2: 1}


@pytest.mark.unit
class TestSeenFromABoard:
    def test_splits_this_board_from_the_others_grouped_by_board(self) -> None:
        a, b, c, d = _waiting(2, 1), _waiting(1, 2), _waiting(3, 3), _waiting(2, 4)

        seen = WaitingOnYou((a, b, c, d)).seen_from(1)

        assert seen.here == (b,)
        assert seen.elsewhere == (
            BoardWaiting(board_id=2, board_name="B2", tasks=(a, d)),
            BoardWaiting(board_id=3, board_name="B3", tasks=(c,)),
        )
        assert (seen.here_count, seen.elsewhere_count) == (1, 3)

    def test_a_board_with_nothing_still_shows_the_others(self) -> None:
        seen = WaitingOnYou((_waiting(2, 1), _waiting(2, 2))).seen_from(1)

        assert (seen.here, seen.here_count, seen.elsewhere_count) == ((), 0, 2)
        assert [group.count for group in seen.elsewhere] == [2]

    def test_nothing_anywhere(self) -> None:
        seen = WaitingOnYou(()).seen_from(1)

        assert (seen.here, seen.elsewhere, seen.here_count, seen.elsewhere_count) == ((), (), 0, 0)


@pytest.mark.unit
class TestForAPerson:
    """K413 (D2): "Waiting on you" counts what asks you or anyone; what
    asks someone else is apart, as "Asked others"."""

    def test_keeps_requests_for_anyone_and_for_the_person(self) -> None:
        anyone, mine, theirs = _waiting(1, 1), _waiting(1, 2, ANA), _waiting(2, 3, ANA)

        assert WaitingOnYou((anyone, mine, theirs)).for_person(ANA.id).tasks == (
            anyone,
            mine,
            theirs,
        )

    def test_puts_what_asks_someone_else_apart(self) -> None:
        anyone, theirs = _waiting(1, 1), _waiting(2, 2, ANA)

        waiting = WaitingOnYou((anyone, theirs)).for_person(99)

        assert (waiting.tasks, waiting.asked_others) == ((anyone,), (theirs,))
        assert (waiting.count, waiting.count_by_board) == (1, {1: 1})

    def test_seen_from_a_board_keeps_the_others_apart(self) -> None:
        theirs = _waiting(1, 1, ANA)

        seen = WaitingOnYou((theirs,)).for_person(99).seen_from(1)

        assert (seen.here, seen.asked_others, seen.asked_others_count) == ((), (theirs,), 1)


@pytest.mark.unit
class TestWaitingRequestFor:
    def test_a_request_for_anyone_asks_nobody_in_particular(self) -> None:
        request = _waiting(1, 1).request

        assert (request.asks(ANA.id), request.asks_someone_else(ANA.id)) == (False, False)

    def test_a_directed_request_asks_its_person_and_not_the_others(self) -> None:
        request = _waiting(1, 1, ANA).request

        assert (request.asks(ANA.id), request.asks_someone_else(ANA.id)) == (True, False)
        assert (request.asks(99), request.asks_someone_else(99)) == (False, True)
        assert request.asks_someone_else(None) is True
