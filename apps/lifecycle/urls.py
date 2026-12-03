from django.urls import path

from apps.lifecycle import views

app_name = "lifecycle"

urlpatterns = [
    path("email/unsubscribe/<str:token>/", views.unsubscribe_view, name="unsubscribe"),
    path(
        "email/unsubscribe/<str:token>/undo/",
        views.undo_unsubscribe_view,
        name="undo_unsubscribe",
    ),
]
