from django.urls import path, register_converter
from django.views.generic import RedirectView

from apps.boards import views
from core.canonical import SluggedIdConverter
from core.onboarding_steps import tracks_onboarding_step

# K345: the board's and the card's page take `<id>-<slug>`; the views move
# any other spelling to apps/boards/domain/links.py's URL.
register_converter(SluggedIdConverter, "slugged_id")

app_name = "boards"

urlpatterns = [
    path("boards/new/", views.new_board_view, name="new"),
    path("boards/archived/", views.archived_boards_view, name="archived_boards"),
    # In the Settings hub since K419; the old address keeps its query string.
    path("settings/boards/", views.manage_boards_view, name="manage"),
    path(
        "boards/manage/",
        RedirectView.as_view(pattern_name="boards:manage", permanent=True, query_string=True),
    ),
    # The onboarding assistant (K189): one question per screen, all under
    # /boards/ so its checks go through the app's routes (K183). Each screen
    # records `onboarding_step_viewed` when it renders (K320).
    path("boards/welcome/", tracks_onboarding_step("app")(views.welcome_app_view), name="welcome"),
    path(
        "boards/welcome/connect/",
        tracks_onboarding_step("connect")(views.welcome_connect_view),
        name="welcome_connect",
    ),
    path(
        "boards/welcome/talk/",
        tracks_onboarding_step("talk")(views.welcome_talk_view),
        name="welcome_talk",
    ),
    path(
        "boards/welcome/board/",
        tracks_onboarding_step("board_manual")(views.welcome_board_view),
        name="welcome_board",
    ),
    path(
        "boards/welcome/ready/",
        tracks_onboarding_step("ready")(views.welcome_ready_view),
        name="welcome_ready",
    ),
    path("b/<slugged_id:board_id>/", views.board_view, name="board"),
    path("b/<int:board_id>/live/", views.board_live_view, name="live"),
    path("b/<int:board_id>/rename/", views.rename_board_view, name="rename"),
    # K409.1: the board's settings section; its index is the phone's home of it.
    path("b/<int:board_id>/settings/", views.board_settings_view, name="settings"),
    path("b/<int:board_id>/settings/general/", views.board_general_view, name="settings_general"),
    path("b/<int:board_id>/settings/access/", views.access_view, name="access"),
    path("b/<int:board_id>/access/", views.old_access_view, name="old_access"),
    path(
        "b/<int:board_id>/access/visibility/",
        views.access_visibility_view,
        name="access_visibility",
    ),
    path("b/<int:board_id>/access/members/", views.access_add_member_view, name="access_add"),
    path(
        "b/<int:board_id>/access/members/<int:person_id>/remove/",
        views.access_remove_member_view,
        name="access_remove",
    ),
    path("b/<int:board_id>/settings/fields/", views.card_fields_view, name="card_fields"),
    path(
        "b/<int:board_id>/settings/fields/<str:key>/",
        views.edit_card_field_view,
        name="edit_card_field",
    ),
    path(
        "b/<int:board_id>/settings/watch-url/",
        views.rotate_watch_url_view,
        name="rotate_watch_url",
    ),
    path("b/<int:board_id>/archive/", views.archive_board_view, name="archive"),
    path("b/<int:board_id>/unarchive/", views.unarchive_board_view, name="unarchive"),
    path("b/<int:board_id>/keep-running/", views.keep_running_view, name="keep_running"),
    path("b/<int:board_id>/archived/", views.archived_view, name="archived"),
    path("b/<slugged_id:board_id>/t/<slugged_id:task_id>/", views.board_task_view, name="task"),
    path("b/<int:board_id>/switcher/", views.switcher_options_view, name="switcher_options"),
    path("b/<int:board_id>/columns/", views.add_column_view, name="add_column"),
    path("b/<int:board_id>/columns/order/", views.reorder_columns_view, name="reorder_columns"),
    path("columns/<int:column_id>/trigger/", views.column_trigger_view, name="column_trigger"),
    path("columns/<int:column_id>/rename/", views.rename_column_view, name="rename_column"),
    path("columns/<int:column_id>/remove/", views.remove_column_view, name="remove_column"),
]
