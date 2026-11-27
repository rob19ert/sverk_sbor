"""Сигналы склада — к ним на шаге уведомлений подключится колокольчик.

stock_low(item, total, user) — общий остаток позиции опустился до минимального
    (был выше item.min_stock, стал равен ему или ниже). Отправляется один раз
    при пересечении; пока остаток лежит ниже минимума, повторов нет.
    Если item.min_stock = 0 (минимум не задан), сигнала нет.
    Отправляется внутри транзакции операции.

writeoff_needs_confirmation(operation, user) — сборщик списал под задачу, списание
    ждёт подтверждения. Получатель — operation.task.responsible_manager.
    Списания руководителя и администратора подтверждаются сразу — сигнала нет.

discrepancy_reported(discrepancy, user) — кто-то сообщил о расхождении в коробке.
    Получатель — администраторы.
"""
from django.dispatch import Signal

stock_low = Signal()
writeoff_needs_confirmation = Signal()
discrepancy_reported = Signal()
