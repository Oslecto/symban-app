import pytest

from apps.boards.domain.exceptions import UnknownProcessArea
from apps.boards.domain.onboarding import ONBOARDING_GUIDE
from apps.boards.domain.process_models import PROCESS_MODELS
from apps.boards.usecases import get_onboarding_guide


@pytest.mark.unit
class TestGetOnboardingGuide:
    def test_without_an_area_it_is_the_guide_and_the_six_areas(self) -> None:
        result = get_onboarding_guide.execute()

        assert result.guide == ONBOARDING_GUIDE
        assert result.areas == PROCESS_MODELS
        assert len(result.areas) == 6
        assert result.area is None

    def test_with_an_area_it_adds_that_area_s_drafts(self) -> None:
        result = get_onboarding_guide.execute("accounts_payable")

        assert result.area is not None
        assert result.area.model.key == "accounts_payable"
        assert [agent.name for agent in result.area.agents] == ["Coordinator", "Triage"]
        assert result.area.playbook.startswith("# Bills to pay: stages and rules\n")

    def test_refuses_an_unknown_area(self) -> None:
        with pytest.raises(UnknownProcessArea):
            get_onboarding_guide.execute("finance")
