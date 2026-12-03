import base64
import json

import pytest

from apps.tasks.domain.exceptions import InvalidCursor
from apps.tasks.domain.filters import TaskFilter
from apps.tasks.domain.pages import PageQuery, decode_cursor, encode_cursor, next_cursor
from apps.tasks.domain.statuses import AgentStatus

QUERY = PageQuery(board_id=1, column_id=None, include_archived=True, compact=True)


@pytest.mark.unit
class TestCursor:
    def test_round_trips_the_last_id_of_the_page(self) -> None:
        assert decode_cursor(encode_cursor(119, QUERY), QUERY) == 119

    def test_a_cursor_from_before_top_level_only_still_reads(self) -> None:
        # Handed out before K82, mid-way through an agent's pages.
        fields = {"after": 119, "board_id": 1, "column_id": None}
        fields |= {"include_archived": True, "compact": True}
        old = base64.urlsafe_b64encode(json.dumps(fields).encode()).decode().rstrip("=")

        assert decode_cursor(old, QUERY) == 119

    def test_a_tag_filter_round_trips_and_a_bad_one_is_invalid(self) -> None:
        query = PageQuery(
            board_id=1, column_id=None, include_archived=True, compact=True, tag_ids=(1, 4)
        )
        assert decode_cursor(encode_cursor(119, query), query) == 119

        fields = {"after": 119, "board_id": 1, "column_id": None}
        fields |= {"include_archived": True, "compact": True, "top_level_only": False}
        for tag_ids in ("1", [1, "x"]):
            bad = (
                base64.urlsafe_b64encode(json.dumps({**fields, "tag_ids": tag_ids}).encode())
                .decode()
                .rstrip("=")
            )
            with pytest.raises(InvalidCursor, match=r"^Invalid cursor\.$"):
                decode_cursor(bad, QUERY)

    def test_a_task_filter_round_trips(self) -> None:
        # K176: a cursor handed out before the filters reads as no filter,
        # which the first test of this class already proves.
        task_filter = TaskFilter(7, AgentStatus.WORKING, waiting=False, stalled=True)
        query = PageQuery(
            board_id=1, column_id=None, include_archived=True, compact=True, task_filter=task_filter
        )

        assert decode_cursor(encode_cursor(119, query), query) == 119

    def test_a_person_and_text_filter_round_trips(self) -> None:
        task_filter = TaskFilter(assignee_person_id=3, q="Webhook", q_in_description=True)
        query = PageQuery(
            board_id=1,
            column_id=None,
            include_archived=True,
            compact=False,
            task_filter=task_filter,
        )

        assert decode_cursor(encode_cursor(119, query), query) == 119

    def test_a_cursor_from_before_the_person_and_text_filters_still_reads(self) -> None:
        # Handed out by K176's list_tasks, before K203.4 added three fields.
        k176_filter: dict[str, object] = {"assignee_agent_id": 7, "agent_status": "working"}
        k176_filter |= {"waiting": None, "stalled": None}
        fields: dict[str, object] = {"after": 119, "board_id": 1, "column_id": None}
        fields["include_archived"] = True
        fields |= {"compact": True, "top_level_only": False, "task_filter": k176_filter}
        old = base64.urlsafe_b64encode(json.dumps(fields).encode()).decode().rstrip("=")
        query = PageQuery(
            board_id=1,
            column_id=None,
            include_archived=True,
            compact=True,
            task_filter=TaskFilter(7, AgentStatus.WORKING),
        )

        assert decode_cursor(old, query) == 119

    def test_a_task_filter_that_is_not_an_object_is_invalid(self) -> None:
        fields: dict[str, object] = {"after": 119, "board_id": 1, "column_id": None}
        fields["include_archived"] = True
        fields |= {"compact": True, "task_filter": "x"}
        bad = base64.urlsafe_b64encode(json.dumps(fields).encode()).decode().rstrip("=")

        with pytest.raises(InvalidCursor, match=r"^Invalid cursor\.$"):
            decode_cursor(bad, QUERY)

    def test_is_url_safe_text_without_padding(self) -> None:
        cursor = encode_cursor(119, QUERY)

        assert cursor.isascii()
        assert not set(cursor) & set("+/=")

    @pytest.mark.parametrize(
        "other",
        [
            PageQuery(board_id=2, column_id=None, include_archived=True, compact=True),
            PageQuery(board_id=1, column_id=9, include_archived=True, compact=True),
            PageQuery(board_id=1, column_id=None, include_archived=False, compact=True),
            PageQuery(board_id=1, column_id=None, include_archived=True, compact=False),
            PageQuery(
                board_id=1, column_id=None, include_archived=True, compact=True, top_level_only=True
            ),
            PageQuery(
                board_id=1,
                column_id=None,
                include_archived=True,
                compact=True,
                tag_ids=(4,),
            ),
            PageQuery(
                board_id=1,
                column_id=None,
                include_archived=True,
                compact=True,
                task_filter=TaskFilter(waiting=True),
            ),
        ],
    )
    def test_a_cursor_of_another_board_or_filter_is_invalid(self, other: PageQuery) -> None:
        cursor = encode_cursor(119, QUERY)

        with pytest.raises(InvalidCursor, match=r"^Invalid cursor\.$"):
            decode_cursor(cursor, other)

    @pytest.mark.parametrize(
        "cursor",
        [
            "",
            "not base64!",
            "e30",  # {}
            "WzFd",  # [1]
            "bm90IGpzb24",  # not json
            "eyJhZnRlciI6ICIxIn0",  # {"after": "1"}
            "/w",  # not UTF-8
        ],
    )
    def test_a_malformed_cursor_is_invalid(self, cursor: str) -> None:
        with pytest.raises(InvalidCursor, match=r"^Invalid cursor\.$"):
            decode_cursor(cursor, QUERY)


@pytest.mark.unit
class TestNextCursor:
    def test_an_extra_row_means_another_page_after_the_last_one_kept(self) -> None:
        cursor = next_cursor([3, 5, 8], 2, QUERY)

        assert cursor is not None
        assert decode_cursor(cursor, QUERY) == 5

    @pytest.mark.parametrize("row_ids", [[], [3], [3, 5]])
    def test_no_extra_row_is_the_last_page(self, row_ids: list[int]) -> None:
        assert next_cursor(row_ids, 2, QUERY) is None
