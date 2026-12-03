import pytest

from apps.integrations._payload_helpers import real_payload
from apps.integrations.domain.answers import form_answers


@pytest.mark.unit
class TestTypeform:
    def test_the_documented_response_is_one_line_per_answer(self) -> None:
        text = form_answers(real_payload("typeform_form_response.json"))

        assert text is not None
        lines = text.split("\n")
        assert len(lines) == 13
        assert lines[0] == (
            "Thanks, {{answer_60906475}}! What's it like where you live? Tell us in a few "
            "sentences.: It's cold right now! I live in an older medium-sized city with a "
            "university. Geographically, the area is hilly."
        )
        assert lines[1] == (
            "If you're OK with our city management following up if they have further "
            "questions, please give us your email address.: laura@example.com"
        )
        assert lines[2] == "What is your first name?: Laura"
        assert lines[3] == "When did you move to the place where you live?: 2005-10-15"
        assert lines[4] == (
            "Which pictures do you like? You can choose as many as you like.: London, Sydney"
        )
        assert lines[5].endswith("5 is excellent weather: 5")
        assert lines[6].endswith("will not be shared.: Yes")
        assert lines[7] == "Which of these cities is your favorite?: London"
        assert lines[8] == "Do you have a favorite city we haven't listed?: No"
        assert lines[12] == (
            "Book a time with me: https://calendly.com/scheduled_events/EVENT_TYPE/invitees/INVITEE"
        )

    def test_an_other_choice_shows_its_text(self) -> None:
        payload = _typeform(
            {"type": "choice", "choice": {"other": "Lisbon"}, "field": {"id": "f1"}},
            {
                "type": "choices",
                "choices": {"labels": ["Rome"], "other": "Oslo"},
                "field": {"id": "f1"},
            },
        )

        assert form_answers(payload) == "City?: Lisbon\nCity?: Rome, Oslo"

    def test_a_question_missing_from_the_definition_is_named_by_its_ref(self) -> None:
        payload = _typeform(
            {"type": "number", "number": 3, "field": {"id": "zz", "ref": "nps"}},
            {"type": "number", "number": 4, "field": {"id": "zz"}},
            {"type": "number", "number": 5},
        )

        assert form_answers(payload) == "nps: 3\nzz: 4\nAnswer: 5"

    def test_an_answer_of_an_unknown_kind_is_compact_json(self) -> None:
        payload = _typeform(
            {
                "type": "payment",
                "payment": {"amount": "10", "success": True},
                "field": {"id": "f1"},
            },
            "not an answer",
        )

        assert form_answers(payload) == 'City?: {"amount":"10","success":true}'

    def test_a_response_without_answers_is_empty(self) -> None:
        assert form_answers({"form_response": {}}) == ""


@pytest.mark.unit
class TestTally:
    def test_the_documented_response_is_one_line_per_answered_field(self) -> None:
        text = form_answers(real_payload("tally_form_response.json"))

        assert text is not None
        lines = text.split("\n")
        assert lines[:11] == [
            "utm_campaign: newsletter",
            "Score: 20",
            "Type: Hard",
            "Text: Hello",
            "Number: 10",
            "Email: alice@example.com",
            "Phone number: +32491223344",
            "Website: example.com",
            "Date: 2023-06-28",
            "Time: 12:00",
            "Long text: Hello world",
        ]
        assert "Checkboxes (Soccer): No" in lines
        assert "Checkboxes (Swimming): Yes" in lines
        assert "File upload: Tally_Icon.png (https://storage.googleapis.com/" in text

    def test_chosen_options_show_their_text(self) -> None:
        text = form_answers(real_payload("tally_form_response.json"))

        assert text is not None
        lines = text.split("\n")
        assert "Multiple choice: In progress" in lines
        assert "Checkboxes: Swimming, Skiing" in lines
        assert "Ranking: Pear, Apple, Banana" in lines

    def test_an_unanswered_field_is_left_out(self) -> None:
        payload = {
            "data": {
                "fields": [
                    {"label": "Name", "value": None},
                    {"label": "Age", "value": 40},
                    {"value": "no label"},
                    "not a field",
                ]
            }
        }

        assert form_answers(payload) == "Age: 40\nAnswer: no label"

    def test_an_option_id_without_its_option_shows_the_id(self) -> None:
        payload = {
            "data": {
                "fields": [
                    {
                        "label": "Pick",
                        "value": ["a", "b"],
                        "options": [{"id": "a", "text": "Alpha"}],
                    },
                ]
            }
        }

        assert form_answers(payload) == "Pick: Alpha, b"

    def test_a_file_without_a_url_shows_its_name(self) -> None:
        payload = {
            "data": {
                "fields": [
                    {"label": "CV", "value": [{"name": "cv.pdf"}, {"url": "https://x.example/a"}]},
                ]
            }
        }

        assert form_answers(payload) == "CV: cv.pdf, https://x.example/a"


@pytest.mark.unit
@pytest.mark.parametrize(
    "payload",
    [[], {"title": "x"}, {"form_response": "x"}, {"data": {"fields": "x"}}, {"data": "x"}],
)
def test_anything_else_has_no_answers(payload: object) -> None:
    assert form_answers(payload) is None


def _typeform(*answers: object) -> dict[str, object]:
    return {
        "form_response": {
            "definition": {"fields": [{"id": "f1", "title": "City?"}, "not a field"]},
            "answers": list(answers),
        }
    }


@pytest.mark.unit
class TestOddIds:
    """Review of #223: an id that is an object or a list must not crash the
    helper (a 500 on /hooks/ and in preview_integration)."""

    def test_a_tally_value_of_objects_with_options_shows_them_as_json(self) -> None:
        payload = {"data": {"fields": [{"label": "f", "value": [{"a": 1}], "options": []}]}}

        assert form_answers(payload) == 'f: {"a":1}'

    def test_a_tally_option_with_an_odd_id_is_skipped(self) -> None:
        payload = {
            "data": {
                "fields": [
                    {
                        "label": "f",
                        "value": ["x"],
                        "options": [{"id": ["x"], "text": "No"}, {"id": "x", "text": "Yes"}],
                    },
                ]
            }
        }

        assert form_answers(payload) == "f: Yes"

    def test_a_typeform_field_with_an_odd_id_is_named_by_its_ref(self) -> None:
        payload = {
            "form_response": {
                "definition": {
                    "fields": [{"id": {"x": 1}, "title": "Odd"}, {"id": 7, "title": "Seven"}]
                },
                "answers": [
                    {"type": "text", "text": "a", "field": {"id": {"x": 1}, "ref": "r1"}},
                    {"type": "text", "text": "b", "field": {"id": 7}},
                ],
            }
        }

        assert form_answers(payload) == "r1: a\nSeven: b"
