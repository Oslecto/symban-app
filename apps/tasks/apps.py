from django.apps import AppConfig
from django.core.checks import Tags, register


class TasksConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.tasks"
    label = "tasks"

    def ready(self) -> None:
        from apps.tasks.checks import attachments_storage

        register(attachments_storage, Tags.files, deploy=True)
