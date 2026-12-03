from django.contrib.auth import views as auth_views
from django.urls import path

from core import views

app_name = "core"

urlpatterns = [
    # The public site, for everyone (K183); the app's home is /boards/.
    path("", views.home_view, name="home"),
    path("software-factory/", views.software_factory_view, name="software_factory"),
    path("boards/", views.my_boards_view, name="my_boards"),
    # The workspace's Settings hub (K419); its pages live under it.
    path("settings/", views.settings_view, name="settings"),
    # Django's auth views: LoginView is already @login_not_required, and
    # LogoutView only accepts POST (a GET link could sign a person out).
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("signed-out/", views.signed_out_view, name="signed_out"),
    # No trailing slash: railway.toml points the health check at `/healthz`.
    path("healthz", views.healthz_view, name="healthz"),
    # For crawlers (K244), at the root where they look for them.
    path("robots.txt", views.robots_view, name="robots"),
    path("sitemap.xml", views.sitemap_view, name="sitemap"),
    # The legal pages (K245), linked from the landing's footer and the sign-up.
    path("terms/", views.legal_view, {"page": "terms"}, name="terms"),
    path("privacy/", views.legal_view, {"page": "privacy"}, name="privacy"),
]
