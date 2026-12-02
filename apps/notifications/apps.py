from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    name = "apps.notifications"
    verbose_name = "Уведомления"

    def ready(self):
        from apps.projects.signals import project_returned
        from apps.stock.signals import discrepancy_reported, stock_low, writeoff_needs_confirmation
        from apps.tasks.signals import task_assigned, task_commented, task_returned, task_sent_to_review

        from . import receivers as r

        # Каждый сигнал раздела → своё уведомление (кто получает — в receivers.py).
        for signal, handler in [
            (task_assigned, r.on_task_assigned),
            (task_sent_to_review, r.on_task_sent_to_review),
            (task_returned, r.on_task_returned),
            (task_commented, r.on_task_commented),
            (project_returned, r.on_project_returned),
            (writeoff_needs_confirmation, r.on_writeoff_needs_confirmation),
            (discrepancy_reported, r.on_discrepancy_reported),
            (stock_low, r.on_stock_low),
        ]:
            signal.connect(handler, dispatch_uid=f"notifications_{handler.__name__}")
