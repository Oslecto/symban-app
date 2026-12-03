"""Shared by the task use cases: whose connection a status change on the
timeline came through (K240.2, approval #221 decision 4)."""

from dataclasses import replace

from apps.agents.gateways import workspace_token_gateway
from apps.tasks.domain.timeline import ActivityEntry, status_credential_id
from apps.tasks.usecases._assignees import credential_via


def with_status_via(workspace_id: int, entries: list[ActivityEntry]) -> list[ActivityEntry]:
    """The entries, each status change with its `via` when its credential
    is one of the workspace's tokens or OAuth connections. A credential of
    another workspace stays unnamed. One query, none without a credential."""
    credentials = {entry.id: status_credential_id(entry) for entry in entries}
    ids = {credential_id for credential_id in credentials.values() if credential_id is not None}
    if not ids:
        return entries
    rows = workspace_token_gateway.list_in_workspace(workspace_id, ids)
    via = {row.pk: credential_via(row) for row in rows}
    named = []
    for entry in entries:
        credential_id = credentials[entry.id]
        named.append(entry if credential_id is None else replace(entry, via=via.get(credential_id)))
    return named
