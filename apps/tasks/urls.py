from django.urls import path

from apps.tasks import views

app_name = "tasks"

urlpatterns = [
    # K400.2: workspace Owners (K400.3: team leaders) only; 403 for anyone else.
    path("reports/", views.reports_view, name="reports"),
    path("c/<int:column_id>/tasks/", views.create_task_view, name="create"),
    path("t/<int:task_id>/", views.task_view, name="detail"),
    # K284: public, no trailing slash (the documented URL agents curl).
    path(
        "b/<int:board_id>/version/<str:watch_key>",
        views.watch_version_view,
        name="watch_version",
    ),
    path("t/<int:task_id>/live/", views.task_live_view, name="live"),
    path(
        "b/<int:board_id>/notifications/",
        views.board_notifications_view,
        name="board_notifications",
    ),
    path("t/<int:task_id>/edit/", views.edit_task_view, name="edit"),
    path("t/<int:task_id>/fields/", views.field_value_view, name="field"),
    path("t/<int:task_id>/description/checklist/", views.checklist_view, name="checklist"),
    path("t/<int:task_id>/move/", views.move_task_view, name="move"),
    path("t/<int:task_id>/column/", views.move_to_column_view, name="column"),
    path("t/<int:task_id>/comments/", views.comment_view, name="comment"),
    path("t/<int:task_id>/archive/", views.archive_view, name="archive"),
    path("t/<int:task_id>/unarchive/", views.unarchive_view, name="unarchive"),
    path("t/<int:task_id>/subtasks/", views.add_subtask_view, name="subtasks"),
    path("t/<int:task_id>/parent/", views.set_parent_view, name="parent"),
    path("t/<int:task_id>/dependencies/", views.set_dependencies_view, name="dependencies"),
    path("t/<int:task_id>/attachments/", views.attachments_view, name="attachments"),
    path(
        "t/<int:task_id>/attachments/<uuid:attachment_id>/remove/",
        views.remove_attachment_view,
        name="remove_attachment",
    ),
    path("t/<int:task_id>/labels/", views.labels_view, name="labels"),
    path("t/<int:task_id>/labels/new/", views.label_new_view, name="label_new"),
    path("t/<int:task_id>/labels/<int:tag_id>/edit/", views.label_edit_view, name="label_edit"),
    path("t/<int:task_id>/labels/<int:tag_id>/", views.label_update_view, name="label_update"),
    path(
        "t/<int:task_id>/labels/<int:tag_id>/toggle/",
        views.label_toggle_view,
        name="label_toggle",
    ),
    path(
        "t/<int:task_id>/labels/<int:tag_id>/delete/",
        views.label_delete_view,
        name="label_delete",
    ),
    path("t/<int:task_id>/assignees/", views.assign_view, name="assign"),
    path("t/<int:task_id>/assignees/remove/", views.unassign_view, name="unassign"),
    # K85.2: the attachment's `url` (domain.attachments.attachment_path).
    path("files/<uuid:attachment_id>/<str:filename>", views.attachment_view, name="attachment"),
    # K308.1: the same file as a page (no JS) or the viewer's fragment (htmx).
    path(
        "files/<uuid:attachment_id>/<str:filename>/preview",
        views.attachment_preview_view,
        name="attachment_preview",
    ),
    # K308.3: a PDF's bytes for the preview's <iframe>, the only framed route.
    path(
        "files/<uuid:attachment_id>/<str:filename>/inline",
        views.attachment_inline_view,
        name="attachment_inline",
    ),
    # K312: an HTML file's start for the preview's <iframe sandbox="">.
    path(
        "files/<uuid:attachment_id>/<str:filename>/sandbox",
        views.attachment_sandbox_view,
        name="attachment_sandbox",
    ),
    # K434: where an upload link (create_upload_link) takes its one file.
    path("upload/<str:token>", views.upload_view, name="upload"),
    path("mentions/seen/", views.mentions_seen_view, name="mentions_seen"),
    path("approvals/<int:request_id>/answer/", views.answer_approval_view, name="answer"),
]
