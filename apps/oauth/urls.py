from django.urls import path

from apps.oauth import views

# Mounted under /oauth/ in the toolkit's namespace (`oauth2_provider`): its
# metadata view reverses these names to list the endpoints.
urlpatterns = [
    path("authorize/", views.authorize, name="authorize"),
    path("token/", views.token, name="token"),
    path("revoke/", views.revoke, name="revoke-token"),
    path("register/", views.register, name="dcr-register"),
    path("register/<str:client_id>/", views.client_configuration, name="dcr-register-management"),
]

# Mounted at the site root: RFC 8414 and RFC 9728 fix these paths.
well_known_urlpatterns = [
    path(".well-known/oauth-authorization-server", views.server_metadata),
    path(".well-known/oauth-protected-resource", views.resource_metadata),
    path(".well-known/oauth-protected-resource/mcp", views.resource_metadata),
    path(".well-known/mcp-registry-auth", views.mcp_registry_auth),
]
