from django.conf import settings

from apps.agents.domain.webhooks import (
    normalize_webhook_url,
    pick_public_address,
    webhook_target,
)
from apps.agents.gateways import webhook_host_gateway


def execute(url: str) -> str:
    """The checked IP address to connect to for the webhook `url` (SSRF).

    Called when the URL is saved and again right before every send: a name
    that was public at save time can be pointed at our network later. The
    sender must connect to the returned address (sending the URL's host in
    the Host header / TLS SNI) instead of resolving the name a second time.

    WEBHOOK_ALLOW_PRIVATE_HOSTS lets loopback and LAN receivers through for
    local development only; production refuses to boot with it on.

    Raises InvalidWebhookUrl (WebhookHostNotAllowed, WebhookHostUnresolvable).
    """
    allow_private = settings.WEBHOOK_ALLOW_PRIVATE_HOSTS
    normalized = normalize_webhook_url(url, allow_private_hosts=allow_private)
    addresses = webhook_host_gateway.resolve(webhook_target(normalized))
    return pick_public_address(addresses, allow_private_hosts=allow_private)
