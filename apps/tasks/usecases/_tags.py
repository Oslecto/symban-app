from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.tasks.domain.tags import TagData
from apps.tasks.gateways import tag_gateway


def task_tags(task_id: int) -> tuple[TagData, ...]:
    """The task's tags in board order."""
    return tuple(
        TagData(id=tag.id, name=tag.name, color=tag.color)
        for tag in tag_gateway.tags_of_task(task_id)
    )


def saved_tag(event: AgentEvent) -> TagData:
    """The tag a replayed create or update stored. The first call's result,
    not the row as it is now."""
    saved = event_gateway.get_result(event)["tag"]
    return TagData(id=int(saved["id"]), name=str(saved["name"]), color=str(saved["color"]))
