"""django-oauth-toolkit's clients (`Application`, K107)."""

from datetime import datetime

from django.db.models import Exists, OuterRef
from oauth2_provider.models import Application

from apps.agents.models import WorkspaceToken


def count_registered_since(since: datetime) -> int:
    """Clients that registered themselves (RFC 7591) since then; clients an
    admin created do not count."""
    return Application.objects.filter(
        registration_source=Application.RegistrationSource.DCR, created__gte=since
    ).count()


def find_by_client_id(client_id: str) -> Application | None:
    return Application.objects.filter(client_id=client_id).first()


def delete_unconnected_registered_before(cutoff: datetime) -> int:
    """Delete the self-registered clients older than `cutoff` that no
    connection names, revoked or not (those stay: agents 0014 protects the
    audit row). Their tokens and grants go with them (the toolkit's
    cascade). Returns how many clients were deleted."""
    connected = WorkspaceToken.objects.filter(oauth_application=OuterRef("pk"))
    stale = Application.objects.filter(
        registration_source=Application.RegistrationSource.DCR, created__lt=cutoff
    ).exclude(Exists(connected))
    _, by_model = stale.delete()
    return by_model.get(Application._meta.label, 0)
