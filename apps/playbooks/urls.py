from django.urls import path

from apps.playbooks import views

app_name = "playbooks"

PLAYBOOK = "b/<int:board_id>/settings/playbook/"
ROLE = "b/<int:board_id>/settings/agents/<int:agent_id>/role/"
KEEP_RUNNING = "b/<int:board_id>/settings/keep-running/"
MINE = {"mine": True}

urlpatterns = [
    path("playbook/", views.playbook_index_view, name="index"),
    path("playbook/<path:rest>", views.playbook_index_view, name="index_rest"),
    # K409.3: a board's playbook lives in its settings.
    path(PLAYBOOK, views.playbook_view, name="read"),
    path(f"{PLAYBOOK}edit/", views.playbook_edit_view, name="edit"),
    path(f"{PLAYBOOK}history/", views.playbook_history_view, name="history"),
    path(f"{PLAYBOOK}history/<int:version>/", views.playbook_version_view, name="version"),
    path(f"{PLAYBOOK}history/<int:version>/restore/", views.playbook_restore_view, name="restore"),
    path("b/<int:board_id>/playbook/", views.old_playbook_view, name="old_read"),
    path("b/<int:board_id>/playbook/<path:rest>", views.old_playbook_view, name="old_read_rest"),
    # K438: the board's own "Keep it running" instruction, kept like the playbook.
    path(KEEP_RUNNING, views.keep_running_view, name="keep_running"),
    path(f"{KEEP_RUNNING}edit/", views.keep_running_edit_view, name="keep_running_edit"),
    path(f"{KEEP_RUNNING}history/", views.keep_running_history_view, name="keep_running_history"),
    path(
        f"{KEEP_RUNNING}history/<int:version>/",
        views.keep_running_version_view,
        name="keep_running_version",
    ),
    path(
        f"{KEEP_RUNNING}history/<int:version>/restore/",
        views.keep_running_restore_view,
        name="keep_running_restore",
    ),
    # K438.2: the signed-in person's own instruction for the board, under it.
    # No person in the URL: each person only ever reaches their own.
    path(f"{KEEP_RUNNING}mine/", views.keep_running_view, MINE, name="my_keep_running"),
    path(
        f"{KEEP_RUNNING}mine/edit/", views.keep_running_edit_view, MINE, name="my_keep_running_edit"
    ),
    path(
        f"{KEEP_RUNNING}mine/history/",
        views.keep_running_history_view,
        MINE,
        name="my_keep_running_history",
    ),
    path(
        f"{KEEP_RUNNING}mine/history/<int:version>/",
        views.keep_running_version_view,
        MINE,
        name="my_keep_running_version",
    ),
    path(
        f"{KEEP_RUNNING}mine/history/<int:version>/restore/",
        views.keep_running_restore_view,
        MINE,
        name="my_keep_running_restore",
    ),
    # K409.2: an agent's role pages live under its page, in its board's settings.
    path(ROLE, views.role_view, name="role"),
    path(f"{ROLE}edit/", views.role_edit_view, name="role_edit"),
    path(f"{ROLE}history/", views.role_history_view, name="role_history"),
    path(f"{ROLE}history/<int:version>/", views.role_version_view, name="role_version"),
    path(f"{ROLE}history/<int:version>/restore/", views.role_restore_view, name="role_restore"),
    path("agents/<int:agent_id>/role/", views.old_role_view, name="old_role"),
    path("agents/<int:agent_id>/role/<path:rest>", views.old_role_view, name="old_role_rest"),
]
