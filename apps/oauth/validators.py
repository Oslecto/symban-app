"""The OAuth2 validator django-oauth-toolkit is configured with
(OAUTH2_VALIDATOR_CLASS, K107)."""

from typing import Any

from django.conf import settings
from oauth2_provider.oauth2_validators import OAuth2Validator
from oauthlib.common import Request
from oauthlib.oauth2.rfc6749 import errors

from apps.oauth.domain.discovery import ALLOWED_GRANT_TYPES, is_mcp_resource
from apps.oauth.usecases import find_live_connection


class McpOAuth2Validator(OAuth2Validator):
    """The toolkit's validator, narrowed to what /mcp allows.

    - Only the code flow and its refresh (review of #192): the toolkit
      serves any grant a client is registered for, and OAUTH2_GRANT_TYPES_
      SUPPORTED only shapes the metadata. A client_credentials or password
      token would have no consenting person behind it.
    - A code is exchanged, and a refresh honored, only while the approver
      may still use the connection (find_live_connection): the toolkit does
      not check `is_active`, nor workspace membership.
    - One resource (D7): the toolkit checks only that a `resource` (RFC
      8707) is an absolute URI; any value but /mcp is `invalid_target`, on
      a code exchange, the resource inherited from the grant, a refresh.
      `_validate_resource_uris` is the toolkit's single (private) hook for
      those, so the dependency is pinned below 3.5 and
      test_token_endpoint.py fails if a release stops calling it.

    Any: oauthlib's untyped arguments.
    """

    def validate_grant_type(
        self,
        client_id: str,
        grant_type: str,
        client: Any,
        request: Request,
        *args: Any,
        **kwargs: Any,
    ) -> bool:
        if grant_type not in ALLOWED_GRANT_TYPES:
            return False
        allowed: bool = super().validate_grant_type(
            client_id, grant_type, client, request, *args, **kwargs
        )
        return allowed

    def validate_code(
        self, client_id: str, code: str, client: Any, request: Request, *args: Any, **kwargs: Any
    ) -> bool:
        valid = super().validate_code(client_id, code, client, request, *args, **kwargs)
        return bool(valid) and self._person_may_connect(client, request)

    def validate_refresh_token(
        self, refresh_token: str, client: Any, request: Request, *args: Any, **kwargs: Any
    ) -> bool:
        valid = super().validate_refresh_token(refresh_token, client, request, *args, **kwargs)
        return bool(valid) and self._person_may_connect(client, request)

    def _validate_resource_uris(self, request: Request, resources: list[Any]) -> None:
        super()._validate_resource_uris(request, resources)
        for resource in resources:
            if not is_mcp_resource(resource, settings.PUBLIC_BASE_URL):
                raise errors.CustomOAuth2Error(
                    error="invalid_target",
                    description=f"The only resource here is {settings.PUBLIC_BASE_URL}/mcp.",
                    request=request,
                )

    @staticmethod
    def _person_may_connect(client: Any, request: Request) -> bool:
        user = getattr(request, "user", None)
        user_id = None if user is None else user.pk
        return find_live_connection.execute(client.pk, user_id) is not None
