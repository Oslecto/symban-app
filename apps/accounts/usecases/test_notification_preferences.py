import pytest

from apps.accounts.domain.notifications import DEFAULT_PREFERENCES, NotificationPreferences
from apps.accounts.usecases import notification_preferences, set_notification_preferences
from apps.workspaces.factories import MembershipFactory, UserFactory


@pytest.mark.unit
def test_notifications_start_off_and_the_sound_on() -> None:
    assert NotificationPreferences(browser=False, sound=True) == DEFAULT_PREFERENCES


@pytest.mark.integration
@pytest.mark.django_db
class TestNotificationPreferences:
    def test_a_new_member_has_the_defaults(self) -> None:
        membership = MembershipFactory.create()

        assert notification_preferences.execute(membership.user.pk) == DEFAULT_PREFERENCES

    def test_a_person_without_a_workspace_has_the_defaults(self) -> None:
        assert notification_preferences.execute(UserFactory.create().pk) == DEFAULT_PREFERENCES

    def test_reads_what_the_person_saved(self) -> None:
        membership = MembershipFactory.create(notify_browser=True, notify_sound=False)

        assert notification_preferences.execute(membership.user.pk) == NotificationPreferences(
            browser=True, sound=False
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestSetNotificationPreferences:
    def test_saves_both_choices_and_returns_them(self) -> None:
        membership = MembershipFactory.create()
        wanted = NotificationPreferences(browser=True, sound=False)

        saved = set_notification_preferences.execute(
            membership.workspace.pk, membership.user.pk, wanted
        )

        membership.refresh_from_db()
        assert saved == wanted
        assert (membership.notify_browser, membership.notify_sound) == (True, False)

    def test_idempotent_saving_again_lands_on_the_same_choice(self) -> None:
        membership = MembershipFactory.create()
        wanted = NotificationPreferences(browser=True, sound=True)

        set_notification_preferences.execute(membership.workspace.pk, membership.user.pk, wanted)
        set_notification_preferences.execute(membership.workspace.pk, membership.user.pk, wanted)

        membership.refresh_from_db()
        assert (membership.notify_browser, membership.notify_sound) == (True, True)

    def test_turning_both_off(self) -> None:
        membership = MembershipFactory.create(notify_browser=True, notify_sound=True)

        set_notification_preferences.execute(
            membership.workspace.pk,
            membership.user.pk,
            NotificationPreferences(browser=False, sound=False),
        )

        membership.refresh_from_db()
        assert (membership.notify_browser, membership.notify_sound) == (False, False)

    def test_changing_one_person_leaves_the_other(self) -> None:
        ana = MembershipFactory.create()
        bia = MembershipFactory.create(workspace=ana.workspace)

        set_notification_preferences.execute(
            ana.workspace.pk, ana.user.pk, NotificationPreferences(browser=True, sound=False)
        )

        bia.refresh_from_db()
        assert (bia.notify_browser, bia.notify_sound) == (False, True)
