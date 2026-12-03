from datetime import date

import pytest

from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.tasks.domain.field_chips import FieldChip, card_chips, date_chip, face_state, url_chip

TODAY = date(2026, 11, 20)

DEADLINE = FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE, on_card=True)
PR = FieldSpec(key="pr", name="PR link", type=FieldType.URL, on_card=True)
RISK = FieldSpec(
    key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "Medium", "High"), on_card=True
)
ESTIMATE = FieldSpec(key="estimate", name="Estimate (days)", type=FieldType.NUMBER, on_card=True)
OWNER = FieldSpec(key="owner", name="Owner", type=FieldType.TEXT, on_card=True)
NOTES = FieldSpec(key="notes", name="Notes", type=FieldType.TEXT)


@pytest.mark.unit
class TestDateChip:
    @pytest.mark.parametrize(
        ("due", "tone", "relative"),
        [
            (date(2026, 11, 17), "overdue", "overdue by 3 days"),
            (date(2026, 11, 19), "overdue", "overdue by 1 day"),
            (date(2026, 11, 20), "soon", "due today"),
            (date(2026, 11, 21), "soon", "due tomorrow"),
            (date(2026, 11, 22), "soon", "due in 2 days"),
            (date(2026, 11, 23), "", "due in 3 days"),
        ],
    )
    def test_turns_amber_within_two_days_and_red_once_past(
        self, due: date, tone: str, relative: str
    ) -> None:
        chip = date_chip(DEADLINE, due.isoformat(), TODAY)

        assert (chip.tone, chip.spoken) == (tone, f"Deadline {relative}, {due:%b} {due.day}")

    def test_shows_the_day_and_says_how_far_it_is(self) -> None:
        assert date_chip(DEADLINE, "2026-11-28", TODAY) == FieldChip(
            key="deadline",
            kind="date",
            text="Nov 28",
            spoken="Deadline due in 8 days, Nov 28",
        )

    def test_names_the_year_of_a_day_in_another_year(self) -> None:
        chip = date_chip(DEADLINE, "2027-01-05", TODAY)

        assert (chip.text, chip.tone) == ("Jan 5, 2027", "")


@pytest.mark.unit
class TestUrlChip:
    @pytest.mark.parametrize(
        "url",
        [
            "https://github.com/Oslecto/symban-app/pull/331",
            "https://www.github.com/Oslecto/symban-app/pull/331/files",
            "http://github.com/o/r/pull/331#discussion_r1",
        ],
    )
    def test_a_github_pull_request_reads_as_its_number(self, url: str) -> None:
        chip = url_chip(PR, url)

        assert (chip.kind, chip.text) == ("pr", "PR #331")
        assert chip.spoken == "PR link PR #331"
        assert chip.url == url

    @pytest.mark.parametrize(
        "url",
        [
            "https://gitlab.com/group/project/-/merge_requests/42",
            "https://gitlab.com/group/sub/deeper/project/-/merge_requests/42",
            "https://gitlab.com/group/project/-/merge_requests/42/diffs",
            "https://gitlab.com/group/project/-/merge_requests/42#note_9001",
            "https://gitlab.com/group/project/-/merge_requests/42?tab=commits",
            "https://www.gitlab.com/group/project/-/merge_requests/42",
            "http://gitlab.com/group/project/-/merge_requests/42/",
        ],
    )
    def test_a_gitlab_merge_request_reads_as_its_number(self, url: str) -> None:
        chip = url_chip(PR, url)

        assert (chip.kind, chip.text) == ("pr", "MR !42")
        assert chip.spoken == "PR link MR !42"
        assert chip.url == url

    @pytest.mark.parametrize(
        ("url", "host"),
        [
            ("https://github.com/Oslecto/symban-app/issues/12", "github.com"),
            ("https://docs.example.com/a/b?c=1", "docs.example.com"),
            ("https://evil.com/github.com/o/r/pull/1", "evil.com"),
            ("https://evil.com/gitlab.com/g/p/-/merge_requests/1", "evil.com"),
            ("https://gitlab.com.evil.com/g/p/-/merge_requests/1", "gitlab.com.evil.com"),
            ("https://gitlab.example.com/g/p/-/merge_requests/1", "gitlab.example.com"),
            ("https://gitlab.com/g/p/-/issues/1", "gitlab.com"),
            ("https://gitlab.com/p/-/merge_requests/1", "gitlab.com"),
            ("https://gitlab.com/g/p/-/merge_requests/1x", "gitlab.com"),
            ("https://github.com/g/p/-/merge_requests/1", "github.com"),
            ("https://gitlab.com/o/r/pull/1", "gitlab.com"),
        ],
    )
    def test_any_other_link_reads_as_its_host(self, url: str, host: str) -> None:
        chip = url_chip(PR, url)

        assert (chip.kind, chip.text, chip.spoken, chip.url) == (
            "link",
            host,
            f"PR link {host}",
            url,
        )

    @pytest.mark.parametrize(
        "stored",
        ["javascript:alert(1)", "data:text/html,hi", "//evil.com/x", "ftp://files.example.com/a"],
    )
    def test_carries_no_url_unless_it_is_http_or_https(self, stored: str) -> None:
        # The card makes the chip a link only with a url: a stored value
        # that slipped past field_values (an older row) stays plain text.
        assert url_chip(PR, stored).url == ""

    def test_other_chips_carry_no_url(self) -> None:
        chips = card_chips([(DEADLINE, "2026-11-28"), (RISK, "High"), (OWNER, "Ana")], TODAY)

        assert [c.url for c in chips] == ["", "", ""]


@pytest.mark.unit
class TestCardChips:
    def test_one_chip_per_filled_on_card_field_in_field_order(self) -> None:
        chips = card_chips(
            [(DEADLINE, "2026-11-28"), (PR, "https://github.com/o/r/pull/7"), (RISK, "High")],
            TODAY,
        )

        assert [(c.key, c.text) for c in chips] == [
            ("deadline", "Nov 28"),
            ("pr", "PR #7"),
            ("risk", "High"),
        ]

    def test_a_select_is_a_label_pill_colored_by_its_option(self) -> None:
        (low,) = card_chips([(RISK, "Low")], TODAY)
        (high,) = card_chips([(RISK, "High")], TODAY)

        assert low == FieldChip(
            key="risk",
            kind="select",
            text="Low",
            spoken="Risk Low",
            color="green",
        )
        assert high.color == "red"

    def test_a_value_left_by_a_renamed_option_takes_the_first_color(self) -> None:
        (chip,) = card_chips([(RISK, "Severe")], TODAY)

        assert (chip.text, chip.color) == ("Severe", "green")

    def test_a_number_carries_its_name_without_the_unit_note(self) -> None:
        (chip,) = card_chips([(ESTIMATE, "3.5")], TODAY)

        assert (chip.kind, chip.text, chip.spoken) == ("number", "Estimate 3.5", "Estimate 3.5")

    def test_a_text_shows_its_value(self) -> None:
        (chip,) = card_chips([(OWNER, "Ana")], TODAY)

        assert (chip.kind, chip.text, chip.spoken) == ("text", "Ana", "Owner Ana")

    def test_a_field_not_on_the_card_shows_nothing(self) -> None:
        assert card_chips([(NOTES, "Call back")], TODAY) == ()

    def test_a_long_text_never_shows_on_the_card(self) -> None:
        long_text = FieldSpec(key="spec", name="Spec", type=FieldType.LONG_TEXT, on_card=True)

        assert card_chips([(long_text, "Many lines")], TODAY) == ()

    def test_no_values_no_chips(self) -> None:
        assert card_chips([], TODAY) == ()

    def test_at_most_three_chips(self) -> None:
        chips = card_chips(
            [(DEADLINE, "2026-11-28"), (RISK, "Low"), (ESTIMATE, "2"), (OWNER, "Ana")], TODAY
        )

        assert [c.key for c in chips] == ["deadline", "risk", "estimate"]


@pytest.mark.unit
class TestFaceState:
    def test_names_the_on_card_fields_and_the_day_while_one_is_a_date(self) -> None:
        assert face_state((NOTES, DEADLINE, RISK), TODAY) == ((DEADLINE, RISK), "2026-11-20")

    def test_leaves_the_day_out_without_a_date_on_the_card(self) -> None:
        hidden_date = FieldSpec(key="due", name="Due", type=FieldType.DATE)

        assert face_state((hidden_date, RISK), TODAY) == ((RISK,), "")
