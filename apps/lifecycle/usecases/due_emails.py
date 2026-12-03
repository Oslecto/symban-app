"""Who is due which activation or reactivation email now (K322)."""

from django.conf import settings
from django.utils.timezone import now

from apps.lifecycle.domain.eligibility import due_email
from apps.lifecycle.domain.emails import DueEmail
from apps.lifecycle.gateways import owner_gateway


def execute(*, person_id: int | None = None) -> list[DueEmail]:
    """Every owner due an email at this moment, with the kind. Nothing
    while LIFECYCLE_EMAILS_ENABLED is off: no row is written then, so
    turning it on later skips nobody. Whether the email was already sent
    is not checked here: the unique (person, kind) row decides that."""
    start = settings.LIFECYCLE_EMAILS_START
    # Settings refuse to boot with the emails on and no start; a test or a
    # shell that sets one without the other gets nothing, not everyone.
    if not settings.LIFECYCLE_EMAILS_ENABLED or start is None:
        return []
    owners = owner_gateway.eligible_owners(
        joined_since=start,
        excluded_workspace_ids=settings.LIFECYCLE_EMAILS_EXCLUDED_WORKSPACES,
        # The team's own people, as for the sign-up notice (K321; #306).
        excluded_person_ids=settings.INTERNAL_USER_IDS,
        person_id=person_id,
    )
    moment = now()
    due = []
    for owner in owners:
        kind = due_email(owner, moment)
        if kind is not None:
            due.append(DueEmail(owner.person_id, owner.workspace_id, kind))
    return due
