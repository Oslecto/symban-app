"""DNS for webhook hosts (#26). One resource: the system resolver.

Whether an address may be used is the domain's call (pick_public_address);
this module only answers what a host resolves to. The sender connects to the
address it was given, never re-resolving the name, so a DNS answer cannot
change between the check and the connection (DNS rebinding).
"""

import socket

from apps.agents.domain.exceptions import WebhookHostUnresolvable
from apps.agents.domain.webhooks import WebhookTarget


def resolve(target: WebhookTarget) -> list[str]:
    """Every address `target.host` resolves to, in resolver order, no
    duplicates. Raises WebhookHostUnresolvable."""
    try:
        infos = socket.getaddrinfo(target.host, target.port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        # UnicodeError: a label the IDNA codec refuses (e.g. over 63 chars).
        raise WebhookHostUnresolvable() from exc
    return list(dict.fromkeys(str(info[4][0]) for info in infos))
