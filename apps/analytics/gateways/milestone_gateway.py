"""Milestones (K209): firsts recorded once, by their unique constraint."""

from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.models import Milestone


def reached(kind: MilestoneKind, subject_id: int) -> bool:
    """One indexed lookup (the unique constraint's index): the cheap check
    every MCP call that names an agent runs before anything else."""
    return Milestone.objects.filter(kind=kind, subject_id=subject_id).exists()


def claim(kind: MilestoneKind, subject_id: int) -> bool:
    """Record the milestone: True for the one call that does, False when it
    was already there. get_or_create inserts in a savepoint and, on the
    unique constraint's IntegrityError (a concurrent claim that committed
    first), reads the winner's row: only one caller ever gets True."""
    _, created = Milestone.objects.get_or_create(kind=kind, subject_id=subject_id)
    return created
