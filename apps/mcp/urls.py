from django.urls import path

from apps.mcp import views

app_name = "mcp"

urlpatterns = [
    path("mcp", views.mcp_view, name="endpoint"),
]
