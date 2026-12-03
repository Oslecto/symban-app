import pytest

from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.gateways import milestone_gateway
from apps.analytics.models import Milestone


@pytest.mark.integration
@pytest.mark.django_db
class TestClaim:
    def test_the_first_claim_wins_and_the_next_ones_find_it_taken(self) -> None:
        reached_before = milestone_gateway.reached(MilestoneKind.AGENT_CONNECTED, 7)

        first = milestone_gateway.claim(MilestoneKind.AGENT_CONNECTED, 7)
        again = milestone_gateway.claim(MilestoneKind.AGENT_CONNECTED, 7)

        assert (reached_before, first, again) == (False, True, False)
        assert milestone_gateway.reached(MilestoneKind.AGENT_CONNECTED, 7) is True
        assert list(Milestone.objects.values_list("kind", "subject_id")) == [("agent_connected", 7)]

    def test_the_same_id_under_another_kind_is_another_milestone(self) -> None:
        milestone_gateway.claim(MilestoneKind.AGENT_CONNECTED, 7)

        assert milestone_gateway.claim(MilestoneKind.WORKSPACE_FIRST_AGENT, 7) is True
        assert milestone_gateway.reached(MilestoneKind.AGENT_CONNECTED, 8) is False
