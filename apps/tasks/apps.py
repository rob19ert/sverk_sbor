from django.apps import AppConfig


class TasksConfig(AppConfig):
    name = "apps.tasks"
    verbose_name = "Задачи"

    def ready(self):
        from apps.core.comments import register_target
        from apps.core.signals import comment_added
        from apps.projects.signals import project_cancelled

        from . import tails  # noqa: F401 — регистрирует проверки «хвостов»
        from .models import Task
        from .services import cancel_project_tasks
        from .signals import task_commented

        # К задачам можно оставлять комментарии (та же модель, что у проектов).
        register_target(Task)

        # Отмена проекта отменяет его открытые задачи (в той же транзакции).
        project_cancelled.connect(cancel_project_tasks, dispatch_uid="tasks_cancel_with_project")

        def on_comment(sender, target, comment, user, **kwargs):
            if isinstance(target, Task):
                task_commented.send(sender=Task, task=target, comment=comment, user=user)

        comment_added.connect(on_comment, weak=False, dispatch_uid="tasks_comment_added")
