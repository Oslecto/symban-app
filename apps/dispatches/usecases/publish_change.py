from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext, change_credential
from apps.dispatches.domain.events import DispatchEvent, change_event_id
from apps.dispatches.domain.payloads import Change, McpHint, Payload, Subject, WorkspaceEvent
from apps.dispatches.usecases import dispatch_to_workspace
from apps.dispatches.usecases._routing import actor_json, manager_webhook


def execute(
    actor: Actor | None,
    event: DispatchEvent,
    workspace_id: int,
    subject: Subject,
    *,
    revision: int,
    details: Payload,
    board_id: int | None = None,
    hint: McpHint | None = None,
    credential: AuthContext | None = None,
) -> None:
    """Tell the workspace's manager about a committed change that has no
    timeline entry yet (#100): a board, a column, an agent, a credential.

    `revision` is the subject's change counter after the change (0 for a
    change that happens once per subject); with the event and the subject
    it makes the event_id, stable for this committed change. `details`
    say what changed and must never hold a secret, a token, an
    Authorization value or a webhook URL: the caller passes indicators
    (set / not set) instead. `board_id` puts the board in the payload.

    Same routing as publish_task_event: an enabled workspace webhook only,
    never agents' own webhooks, nothing when the manager is the actor. An
    unknown actor (None) is published as null and never matches the
    manager. `credential` is the MCP credential of the call; it is named
    in the change only when no actor is (a workspace token's write without
    as_agent, K65). Call it inside the triggering use case's transaction, only
    when the change happened.
    """
    subscription = manager_webhook(workspace_id, actor)
    if subscription is None:
        return
    dispatch_to_workspace.execute(
        subscription.pk,
        WorkspaceEvent(
            event=event,
            event_id=change_event_id(event, subject.kind, subject.id, revision),
            board_id=board_id,
            change=Change(
                subject=subject,
                revision=revision,
                actor=actor_json(actor),
                details=details,
                credential=change_credential(credential, actor),
            ),
            hint=hint,
        ),
    )
