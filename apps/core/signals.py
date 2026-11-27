"""Общие сигналы.

comment_added(target, comment, user) — пользователь написал комментарий (через форму).
    Служебные комментарии (например, «Возврат в работу») этот сигнал не отправляют:
    о них сообщают сигналы своих разделов.
"""
from django.dispatch import Signal

comment_added = Signal()
