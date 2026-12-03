import pytest

from apps.tasks.domain.approvals import (
    DEFAULT_ACTION_LABEL,
    MAX_ACTION_LABEL_LENGTH,
    MAX_ANSWER_LENGTH,
    MAX_OPTION_LENGTH,
    MAX_OPTIONS,
    MAX_QUESTION_LENGTH,
    Answer,
    ApprovalOption,
    ApprovalState,
    keyed_options,
    normalize_action_label,
    normalize_answer,
    normalize_choices,
    normalize_options,
    normalize_question,
)
from apps.tasks.domain.exceptions import InvalidApprovalAnswer, InvalidApprovalRequest


@pytest.mark.unit
class TestApprovalState:
    def test_lists_the_states_of_the_issue_and_withdrawn(self) -> None:
        # K109 added `withdrawn`: the asking agent was archived.
        assert [state.value for state in ApprovalState] == [
            "open",
            "approved",
            "replied",
            "superseded",
            "withdrawn",
        ]


@pytest.mark.unit
class TestNormalizeQuestion:
    def test_strips_the_ends_and_keeps_inner_line_breaks(self) -> None:
        assert normalize_question("\n  Send the email?\n\n- to Acme\n ") == (
            "Send the email?\n\n- to Acme"
        )

    @pytest.mark.parametrize("question", ["", "   ", "\n"])
    def test_rejects_a_blank_question(self, question: str) -> None:
        with pytest.raises(InvalidApprovalRequest, match=r"^The question is required\.$"):
            normalize_question(question)

    def test_accepts_a_question_at_the_limit(self) -> None:
        assert normalize_question("x" * MAX_QUESTION_LENGTH) == "x" * MAX_QUESTION_LENGTH

    def test_rejects_a_question_over_the_limit(self) -> None:
        with pytest.raises(InvalidApprovalRequest, match=r"at most 2000 characters\.$"):
            normalize_question("x" * (MAX_QUESTION_LENGTH + 1))


@pytest.mark.unit
class TestNormalizeActionLabel:
    @pytest.mark.parametrize("label", [None, "", "   "])
    def test_defaults_to_approve(self, label: str | None) -> None:
        assert normalize_action_label(label) == DEFAULT_ACTION_LABEL == "Approve"

    def test_collapses_whitespace(self) -> None:
        assert normalize_action_label("  Send \n email ") == "Send email"

    def test_accepts_a_label_at_the_limit(self) -> None:
        assert normalize_action_label("x" * MAX_ACTION_LABEL_LENGTH) == "x" * 40

    def test_rejects_a_label_over_the_limit(self) -> None:
        with pytest.raises(InvalidApprovalRequest, match=r"at most 40 characters\.$"):
            normalize_action_label("x" * (MAX_ACTION_LABEL_LENGTH + 1))


@pytest.mark.unit
class TestAnswerApproval:
    def test_approving_without_text_answers_blank(self) -> None:
        assert normalize_answer(None, approve=True) == Answer(ApprovalState.APPROVED, "")

    def test_approving_may_carry_a_note(self) -> None:
        assert normalize_answer("  Go, but cc me \n", approve=True) == Answer(
            ApprovalState.APPROVED, "Go, but cc me"
        )

    def test_replying_keeps_the_text(self) -> None:
        assert normalize_answer("\nNot yet.\n\nWait for Monday. ", approve=False) == Answer(
            ApprovalState.REPLIED, "Not yet.\n\nWait for Monday."
        )

    @pytest.mark.parametrize("text", [None, "", "  \n"])
    def test_a_reply_needs_text(self, text: str | None) -> None:
        with pytest.raises(InvalidApprovalAnswer, match=r"^A reply needs some text\.$"):
            normalize_answer(text, approve=False)

    def test_accepts_an_answer_at_the_limit(self) -> None:
        assert normalize_answer("x" * MAX_ANSWER_LENGTH, approve=False).text == "x" * 2000

    def test_rejects_an_answer_over_the_limit(self) -> None:
        with pytest.raises(InvalidApprovalAnswer, match=r"at most 2000 characters\.$"):
            normalize_answer("x" * (MAX_ANSWER_LENGTH + 1), approve=True)


@pytest.mark.unit
class TestNormalizeOptions:
    def test_no_options_is_a_request_as_before(self) -> None:
        assert normalize_options(None, multiple=False) == ()
        assert normalize_options([], multiple=False) == ()

    def test_collapses_each_label_to_one_line(self) -> None:
        assert normalize_options(["  Ship\n it ", "Wait"], multiple=False) == ("Ship it", "Wait")

    def test_multiple_needs_options(self) -> None:
        with pytest.raises(InvalidApprovalRequest, match="multiple needs options"):
            normalize_options(None, multiple=True)

    @pytest.mark.parametrize("count", [1, MAX_OPTIONS + 1])
    def test_rejects_too_few_or_too_many(self, count: int) -> None:
        with pytest.raises(InvalidApprovalRequest, match=f"2 to {MAX_OPTIONS} options"):
            normalize_options([f"Option {i}" for i in range(count)], multiple=False)

    def test_rejects_a_blank_label(self) -> None:
        with pytest.raises(InvalidApprovalRequest, match="cannot be blank"):
            normalize_options(["Go", "  "], multiple=False)

    def test_rejects_a_long_label(self) -> None:
        with pytest.raises(InvalidApprovalRequest, match=f"at most {MAX_OPTION_LENGTH}"):
            normalize_options(["Go", "x" * (MAX_OPTION_LENGTH + 1)], multiple=False)

    def test_rejects_the_same_label_twice(self) -> None:
        with pytest.raises(InvalidApprovalRequest, match="must differ"):
            normalize_options(["Go", "go "], multiple=False)


@pytest.mark.unit
class TestKeyedOptions:
    def test_keys_go_by_order_from_a(self) -> None:
        assert keyed_options(["Ship", "Wait", "Drop"]) == (
            ApprovalOption("A", "Ship"),
            ApprovalOption("B", "Wait"),
            ApprovalOption("C", "Drop"),
        )


@pytest.mark.unit
class TestNormalizeChoices:
    def test_no_options_takes_no_choices(self) -> None:
        assert normalize_choices(None, (), multiple=False) == ()
        with pytest.raises(InvalidApprovalAnswer, match="has no options"):
            normalize_choices(["A"], (), multiple=False)

    def test_none_given_is_the_recommended_first_option(self) -> None:
        assert normalize_choices(None, ("Ship", "Wait"), multiple=False) == ("A",)
        assert normalize_choices([], ("Ship", "Wait"), multiple=True) == ("A",)

    def test_keys_are_read_in_any_case_and_sorted_by_option_order(self) -> None:
        assert normalize_choices([" c", "a"], ("x", "y", "z"), multiple=True) == ("A", "C")

    def test_single_takes_exactly_one(self) -> None:
        assert normalize_choices(["B"], ("Ship", "Wait"), multiple=False) == ("B",)
        with pytest.raises(InvalidApprovalAnswer, match="exactly one"):
            normalize_choices(["A", "B"], ("Ship", "Wait"), multiple=False)

    def test_rejects_an_unknown_key(self) -> None:
        with pytest.raises(InvalidApprovalAnswer, match=r"Unknown choice: D\. Choose from A, B\."):
            normalize_choices(["D"], ("Ship", "Wait"), multiple=False)

    def test_rejects_a_key_twice(self) -> None:
        with pytest.raises(InvalidApprovalAnswer, match="once"):
            normalize_choices(["A", "a"], ("Ship", "Wait"), multiple=True)
