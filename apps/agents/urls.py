from django.urls import path

from apps.agents import views

app_name = "agents"

urlpatterns = [
    path("agents/", views.agents_view, name="list"),
    # K409.2: an agent lives in its board's settings.
    path("b/<int:board_id>/settings/agents/", views.board_agents_view, name="board_agents"),
    path("b/<int:board_id>/settings/agents/<int:agent_id>/", views.agent_view, name="agent"),
    path("avatars/<uuid:image_id>.webp", views.avatar_view, name="avatar"),
    # K409.3: Connect AI is the workspace's, no longer under "AI & agents".
    path("settings/connect-ai/", views.connect_view, name="connect"),
    path("agents/connect/", views.old_connect_view, name="old_connect"),
    path("agents/<int:agent_id>/edit/", views.edit_agent_view, name="edit"),
    path("agents/<int:agent_id>/archive/", views.archive_agent_view, name="archive"),
    path("agents/<int:agent_id>/restore/", views.restore_agent_view, name="restore"),
    path("agents/<int:agent_id>/token/revoke/", views.revoke_token_view, name="revoke_token"),
    path(
        "agents/oauth-connections/<int:token_id>/revoke/",
        views.revoke_oauth_connection_view,
        name="revoke_oauth_connection",
    ),
    path(
        "agents/workspace-tokens/",
        views.issue_workspace_token_view,
        name="issue_workspace_token",
    ),
    path(
        "agents/workspace-tokens/<int:token_id>/rotate/",
        views.rotate_workspace_token_view,
        name="rotate_workspace_token",
    ),
    path(
        "agents/workspace-tokens/<int:token_id>/revoke/",
        views.revoke_workspace_token_view,
        name="revoke_workspace_token",
    ),
    path("agents/<int:agent_id>/webhook/", views.webhook_view, name="webhook"),
    path("agents/<int:agent_id>/webhook/test/", views.send_test_view, name="send_test"),
    path(
        "agents/<int:agent_id>/webhook/secret/",
        views.rotate_webhook_secret_view,
        name="rotate_webhook_secret",
    ),
    path("agents/workspace-webhook/", views.workspace_webhook_view, name="workspace_webhook"),
    path(
        "agents/workspace-webhook/enable/",
        views.enable_workspace_webhook_view,
        name="enable_workspace_webhook",
    ),
    path(
        "agents/workspace-webhook/disable/",
        views.disable_workspace_webhook_view,
        name="disable_workspace_webhook",
    ),
    path(
        "agents/workspace-webhook/secret/",
        views.rotate_workspace_webhook_secret_view,
        name="rotate_workspace_webhook_secret",
    ),
    path(
        "agents/workspace-webhook/test/",
        views.send_workspace_webhook_test_view,
        name="send_workspace_webhook_test",
    ),
]
