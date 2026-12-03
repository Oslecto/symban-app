from django.urls import path

from apps.integrations import views

app_name = "integrations"

urlpatterns = [
    path("hooks/email/resend/", views.email_hook_view, name="email_hook"),
    path("hooks/<str:public_id>/", views.hook_view, name="hook"),
    path("f/<str:public_id>/", views.public_form_view, name="public_form"),
    # K418 (K409.4): a board's integrations live in its settings; the old
    # pages redirect (the action URLs below stay where they were).
    path("integrations/", views.integrations_view, name="list"),
    path("integrations/<int:integration_id>/", views.old_integration_view, name="old_detail"),
    path(
        "b/<int:board_id>/settings/integrations/",
        views.board_integrations_view,
        name="board",
    ),
    path(
        "b/<int:board_id>/settings/integrations/<int:integration_id>/",
        views.integration_view,
        name="detail",
    ),
    path(
        "integrations/<int:integration_id>/secret/",
        views.generate_secret_view,
        name="generate_secret",
    ),
    path(
        "integrations/<int:integration_id>/secret/paste/",
        views.paste_secret_view,
        name="paste_secret",
    ),
    path(
        "integrations/<int:integration_id>/address/",
        views.email_address_view,
        name="email_address",
    ),
    path(
        "integrations/<int:integration_id>/senders/", views.email_senders_view, name="email_senders"
    ),
    path(
        "integrations/<int:integration_id>/senders/allow/",
        views.allow_sender_view,
        name="allow_sender",
    ),
    path(
        "integrations/<int:integration_id>/email-rules/",
        views.email_rules_view,
        name="email_rules",
    ),
    path("integrations/<int:integration_id>/rename/", views.rename_view, name="rename"),
    path("integrations/<int:integration_id>/enabled/", views.set_enabled_view, name="set_enabled"),
    path("integrations/<int:integration_id>/mapping/", views.mapping_view, name="mapping"),
    path("integrations/<int:integration_id>/preview/", views.preview_view, name="preview"),
    path("integrations/<int:integration_id>/rules/", views.rules_view, name="rules"),
    path("integrations/<int:integration_id>/form/", views.form_config_view, name="form"),
    path(
        "integrations/<int:integration_id>/form/preview/",
        views.form_preview_view,
        name="form_preview",
    ),
    path("integrations/<int:integration_id>/embed/", views.embed_view, name="embed"),
]
