from django.urls import path
from django.views.generic import RedirectView

from apps.workspaces import views

app_name = "workspaces"

urlpatterns = [
    # Members and Teams are pages of the Settings hub since K419; the old
    # addresses answer 301. Their forms still post where they did (K420
    # kept them: a 301 would turn a POST into a GET).
    path("settings/members/", views.members_view, name="members"),
    # K420: a person's page under Members.
    path("settings/members/<int:person_id>/", views.member_view, name="member"),
    path("members/", RedirectView.as_view(pattern_name="workspaces:members", permanent=True)),
    path("members/<int:person_id>/role/", views.change_role_view, name="change_role"),
    path("members/<int:person_id>/remove/", views.remove_member_view, name="remove"),
    path("members/invite/", views.invite_view, name="invite"),
    # The Teams page (K398.3), in the avatar menu since K398.5.
    path("settings/teams/", views.teams_view, name="teams"),
    path("teams/", RedirectView.as_view(pattern_name="workspaces:teams", permanent=True)),
    path("teams/new/", views.create_team_view, name="create_team"),
    path("settings/teams/<int:team_id>/", views.teams_view, name="team"),
    path(
        "teams/<int:team_id>/",
        RedirectView.as_view(pattern_name="workspaces:team", permanent=True),
    ),
    path("teams/<int:team_id>/rename/", views.rename_team_view, name="rename_team"),
    path("teams/<int:team_id>/delete/", views.delete_team_view, name="delete_team"),
    path("teams/<int:team_id>/people/", views.add_team_member_view, name="add_team_member"),
    path(
        "teams/<int:team_id>/people/<int:person_id>/remove/",
        views.remove_team_member_view,
        name="remove_team_member",
    ),
    path(
        "teams/<int:team_id>/people/<int:person_id>/leader/",
        views.set_team_leader_view,
        name="set_team_leader",
    ),
    path(
        "members/invitations/<int:invitation_id>/resend/",
        views.resend_invitation_view,
        name="resend_invitation",
    ),
    path(
        "members/invitations/<int:invitation_id>/revoke/",
        views.revoke_invitation_view,
        name="revoke_invitation",
    ),
    # The accept page (K141.3) and its one other action; before the
    # emailed link's route, which would otherwise take "accept" as a token.
    path("invite/accept/", views.accept_page_view, name="accept_page"),
    path("invite/accept/switch/", views.switch_account_view, name="switch_account"),
    # The emailed link (K141.2): moves the token to the session.
    path("invite/<str:token>/", views.accept_invitation_view, name="accept_invitation"),
    # The public sign-up (K166.2). The pages before the emailed link's
    # route, which would otherwise take "sent" or "finish" as a token; the
    # link's path is signup_gateway.LINK_PATH.
    path("signup/", views.signup_view, name="signup"),
    path("signup/sent/", views.signup_sent_view, name="signup_sent"),
    path("signup/finish/", views.signup_finish_view, name="signup_finish"),
    path("signup/<str:token>/", views.signup_link_view, name="signup_link"),
]
