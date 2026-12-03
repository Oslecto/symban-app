"""K116.2: the token schemes moved from kanban.ia's to Symban's with no
compatibility (Celso, K116 request #44), and authenticate_token already
refuses the old ones. This ends them in the data too, so no screen lists a
dead token as live:

- Static agent and workspace tokens whose prefix is `kia_` are revoked, as
  the Revoke button does (revoked_at). There is no person behind it, so a
  workspace token's revoked_by stays empty and no `workspace_token.revoked`
  webhook is published (credentials have no timeline; #100).
- OAuth access and refresh tokens are deleted, as revoking a connection
  does. Only their checksum is stored, so the scheme cannot be read back;
  every one stored before this migration is `kiao_`/`kior_`. The connection
  rows stay: the client reconnects and approving it again reuses them.

Idempotent: a token already revoked keeps its first revocation time.
Irreversible by nature: reversing changes nothing.
"""

from typing import Any

from django.db import migrations
from django.utils import timezone

OLD_STATIC_SCHEME = "kia_"


# Any: the historical apps registry and the schema editor are untyped here.
def revoke_old_tokens(apps: Any, schema_editor: Any) -> None:
    now = timezone.now()
    for model in ("AgentToken", "WorkspaceToken"):
        rows = apps.get_model("agents", model).objects
        rows.filter(prefix__startswith=OLD_STATIC_SCHEME, revoked_at__isnull=True).update(
            revoked_at=now
        )
    apps.get_model("oauth2_provider", "RefreshToken").objects.all().delete()
    apps.get_model("oauth2_provider", "AccessToken").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ("agents", "0015_agent_archived_at"),
        ("oauth2_provider", "0022_refreshtoken_token_family_index"),
    ]

    operations = [migrations.RunPython(revoke_old_tokens, migrations.RunPython.noop)]
