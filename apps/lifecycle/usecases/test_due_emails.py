from datetime import timedelta
from typing import Any

import pytest

from apps.lifecycle._owner_helpers import an_owner, connect_an_agent, workspace_of, write_on_a_card
from apps.lifecycle.domain.emails import DueEmail, EmailKind
from apps.lifecycle.usecases import due_emails

pytestmark = [pytest.mark.integration, pytest.mark.django_db]


@pytest.mark.usefixtures("emails_on")
def test_lists_each_owner_with_the_email_they_are_due() -> None:
    new = an_owner(joined_ago=timedelta(days=2))
    idle = an_owner(joined_ago=timedelta(days=10))
    write_on_a_card(workspace_of(idle), ago=timedelta(days=4))

    assert due_emails.execute() == [
        DueEmail(new.pk, workspace_of(new).pk, EmailKind.ACTIVATION),
        DueEmail(idle.pk, workspace_of(idle).pk, EmailKind.REACTIVATION),
    ]


@pytest.mark.usefixtures("emails_on")
def test_leaves_out_who_is_due_nothing_yet() -> None:
    an_owner(joined_ago=timedelta(hours=2))
    connected = an_owner(joined_ago=timedelta(days=2))
    connect_an_agent(workspace_of(connected))
    busy = an_owner(joined_ago=timedelta(days=10))
    write_on_a_card(workspace_of(busy), ago=timedelta(hours=5))

    assert due_emails.execute() == []


@pytest.mark.usefixtures("emails_on")
def test_reads_the_start_and_the_excluded_workspaces_from_the_settings(settings: Any) -> None:
    an_owner(joined_ago=timedelta(days=40))
    internal = an_owner(joined_ago=timedelta(days=2))
    kept = an_owner(joined_ago=timedelta(days=2))
    settings.LIFECYCLE_EMAILS_EXCLUDED_WORKSPACES = (workspace_of(internal).pk,)

    assert [due.person_id for due in due_emails.execute()] == [kept.pk]


@pytest.mark.usefixtures("emails_on")
def test_leaves_out_the_internal_accounts(settings: Any) -> None:
    # Approval #306 (the owner): the team's own people (INTERNAL_USER_IDS, K321).
    internal = an_owner(joined_ago=timedelta(days=2))
    kept = an_owner(joined_ago=timedelta(days=2))
    settings.INTERNAL_USER_IDS = [internal.pk]

    assert [due.person_id for due in due_emails.execute()] == [kept.pk]


@pytest.mark.usefixtures("emails_on")
def test_lists_nothing_while_the_emails_are_off(settings: Any) -> None:
    # Everything else on (a start, no workspace left out, a due owner): only
    # the flag stands between this owner and the email (review 14614).
    an_owner(joined_ago=timedelta(days=2))
    assert len(due_emails.execute()) == 1
    settings.LIFECYCLE_EMAILS_ENABLED = False

    assert due_emails.execute() == []


@pytest.mark.usefixtures("emails_on")
def test_lists_nothing_with_no_start(settings: Any) -> None:
    settings.LIFECYCLE_EMAILS_START = None
    an_owner(joined_ago=timedelta(days=2))

    assert due_emails.execute() == []


@pytest.mark.usefixtures("emails_on")
def test_lists_one_person_only_when_asked() -> None:
    an_owner(joined_ago=timedelta(days=2))
    asked = an_owner(joined_ago=timedelta(days=2))

    due = due_emails.execute(person_id=asked.pk)

    assert due == [DueEmail(asked.pk, workspace_of(asked).pk, EmailKind.ACTIVATION)]
