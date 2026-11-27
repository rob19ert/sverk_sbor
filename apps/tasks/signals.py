"""Сигналы задач — к ним на шаге уведомлений подключится колокольчик.

task_assigned(task, users, user)        — users стали исполнителями задачи (user — кто назначил).
task_sent_to_review(task, user)         — задача переведена «На проверку».
task_returned(task, user, comment)      — задачу вернули в работу из «На проверке».
task_commented(task, comment, user)     — к задаче написали комментарий.

Отправляются внутри транзакции действия: если обработчик упадёт, действие не сохранится.
"""
from django.dispatch import Signal

task_assigned = Signal()
task_sent_to_review = Signal()
task_returned = Signal()
task_commented = Signal()
