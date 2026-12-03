from apps.boards.domain.onboarding import ONBOARDING_GUIDE, OnboardingGuide
from apps.boards.domain.process_models import PROCESS_MODELS, area_draft, process_model
from core.user_action import user_action


@user_action("get_onboarding_guide")
def execute(area: str | None = None) -> OnboardingGuide:
    """What an AI follows to set up a person's process by talking to them
    (K148): the interview, the area models and, for `area`, its playbook and
    role drafts. Read-only and the same for everyone, so it takes no actor.

    Raises UnknownProcessArea for an `area` that is not a model's key.
    """
    draft = None if area is None else area_draft(process_model(area))
    return OnboardingGuide(ONBOARDING_GUIDE, PROCESS_MODELS, draft)
