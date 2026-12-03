"""Upload links (K434): how an agent attaches a file without writing its
bytes in the model. An MCP tool (create_upload_link) issues a link for one
task; the agent's shell sends the file to it (`curl -F file=@...`), and the
file becomes an attachment through add_attachment, with its rules.

The link is the authorization: a token only the server can make (an HMAC
of the link's random id under the server's secret), stored only as its
SHA-256, good for one upload within UPLOAD_LINK_TTL. Deriving it from the
id lets a replayed create_upload_link answer with the same URL without
keeping the token anywhere.
"""

import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

UPLOAD_LINK_TTL = timedelta(minutes=10)
# Ties the HMAC to this use, so the same secret signing something else
# never yields a valid upload token.
_TOKEN_SALT = b"symban.upload-link:"


def link_token(secret: str, link_id: UUID) -> str:
    """The link's token: URL-safe base64 of HMAC-SHA256(secret, id), 43
    characters. Unguessable without the secret, the same on every call."""
    mac = hmac.new(secret.encode(), _TOKEN_SALT + link_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode("ascii")


def token_digest(token: str) -> str:
    """What the database keeps of a token, and how a presented one is found."""
    return hashlib.sha256(token.encode()).hexdigest()


def upload_path(token: str) -> str:
    """The upload URL's path (apps/tasks/urls.py, tasks:upload)."""
    return f"/upload/{token}"


def curl_command(url: str) -> str:
    """The shell command that sends a file to the link; <path> is the
    agent's to fill in."""
    return f"curl -sS -F file=@<path> {url}"


@dataclass(frozen=True)
class UploadLink:
    """A link just issued (or replayed): where to send the file and until when."""

    task_id: int
    token: str
    expires_at: datetime

    @property
    def path(self) -> str:
        return upload_path(self.token)
