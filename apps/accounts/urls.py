from django.urls import path

from apps.accounts import views

app_name = "accounts"

urlpatterns = [
    path("settings/account/", views.account_view, name="account"),
    path("settings/account/name/", views.rename_view, name="rename"),
    path("settings/account/photo/", views.photo_view, name="photo"),
    path("settings/account/photo/remove/", views.remove_photo_view, name="remove_photo"),
    path("settings/account/password/", views.password_view, name="password"),
    path("settings/account/notifications/", views.notifications_view, name="notifications"),
    path("settings/account/email/", views.request_email_change_view, name="request_email_change"),
    path(
        "settings/account/email/resend/",
        views.resend_email_change_view,
        name="resend_email_change",
    ),
    path(
        "settings/account/email/cancel/",
        views.cancel_email_change_view,
        name="cancel_email_change",
    ),
    # The result page, with the token kept in the session. Registered before
    # the token URL so "confirm/" is this page.
    path(
        "settings/account/email/confirm/",
        views.email_change_confirm_view,
        name="email_change_confirm",
    ),
    path(
        "settings/account/email/confirm/<str:token>/",
        views.email_change_link_view,
        name="email_change_link",
    ),
    path("password-reset/", views.PasswordResetRequestView.as_view(), name="password_reset"),
    path("password-reset/sent/", views.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path(
        "password-reset/done/",
        views.PasswordResetCompleteView.as_view(),
        name="password_reset_complete",
    ),
    # The emailed link. Django's view swaps the token for "set-password" in
    # the URL (and keeps it in the session) so it never leaks in a Referer.
    path(
        "password-reset/<uidb64>/<token>/",
        views.PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
]
