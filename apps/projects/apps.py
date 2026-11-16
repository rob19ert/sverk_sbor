from django.apps import AppConfig


class ProjectsConfig(AppConfig):
    name = "apps.projects"
    verbose_name = "Проекты"

    def ready(self):
        from apps.core.comments import register_target

        from . import tails  # noqa: F401 — регистрирует проверки «хвостов»
        from .models import Project, ProjectStage

        # К проектам и этапам можно оставлять комментарии.
        register_target(Project)
        register_target(ProjectStage)
