import pytest

from apps.tasks.domain.search import matches_search


@pytest.mark.unit
class TestMatchesSearchByKey:
    @pytest.mark.parametrize("q", ["AL3", "al3", "3", " al3 "])
    def test_finds_the_card_by_its_key_or_number(self, q: str) -> None:
        assert matches_search(q, "AL3", "Deploy the API") is True

    def test_a_part_of_the_number_finds_the_card_too(self) -> None:
        assert matches_search("3", "AL13", "Deploy the API") is True

    def test_another_number_does_not(self) -> None:
        assert matches_search("4", "AL3", "Deploy the API") is False

    def test_letters_alone_do_not_match_the_key(self) -> None:
        # "al" would otherwise match every card of an AL board.
        assert matches_search("al", "AL3", "Deploy the API") is False

    def test_a_subtask_key_matches_whole(self) -> None:
        assert matches_search("k72.1", "K72.1", "Subtask") is True


@pytest.mark.unit
class TestMatchesSearchByTitle:
    def test_finds_a_part_of_the_title_in_any_case(self) -> None:
        assert matches_search("DEPLOY", "AL3", "Fix the deploy script") is True

    def test_ignores_accents_on_both_sides(self) -> None:
        assert matches_search("acao", "AL3", "Revisar ação do botão") is True
        assert matches_search("BOTÃO", "AL3", "Revisar acao do botao") is True

    def test_a_number_in_the_title_matches(self) -> None:
        assert matches_search("2026", "AL3", "Plan for 2026") is True

    def test_other_text_does_not_match(self) -> None:
        assert matches_search("billing", "AL3", "Fix the deploy script") is False

    def test_a_blank_query_matches_every_card(self) -> None:
        assert matches_search("  ", "AL3", "Anything") is True
