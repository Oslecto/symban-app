from django.conf import settings
from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path

from apps.oauth.urls import well_known_urlpatterns

# K448: off, the admin's route does not exist (404), not a redirect to a
# login page an attacker could still try (config/settings/base.py).
admin_urlpatterns: list[URLPattern | URLResolver] = (
    [path("admin/", admin.site.urls)] if settings.DJANGO_ADMIN_ENABLED else []
)

urlpatterns = [
    *admin_urlpatterns,
    path("", include("apps.mcp.urls")),
    path("", include(well_known_urlpatterns)),
    path("oauth/", include(("apps.oauth.urls", "oauth2_provider"), namespace="oauth2_provider")),
    path("", include(("core.urls", "core"), namespace="core")),
    path("", include(("apps.accounts.urls", "accounts"), namespace="accounts")),
    path("", include(("apps.boards.urls", "boards"), namespace="boards")),
    path("", include(("apps.tasks.urls", "tasks"), namespace="tasks")),
    path("", include(("apps.agents.urls", "agents"), namespace="agents")),
    path("", include(("apps.playbooks.urls", "playbooks"), namespace="playbooks")),
    path("", include(("apps.integrations.urls", "integrations"), namespace="integrations")),
    path("", include(("apps.workspaces.urls", "workspaces"), namespace="workspaces")),
    path("", include(("apps.lifecycle.urls", "lifecycle"), namespace="lifecycle")),
]

# K214: the 400 page renders without the request (core.views); 404, 403 and
# 500 are Django's handlers with the templates in core/templates.
handler400 = "core.views.bad_request_view"
