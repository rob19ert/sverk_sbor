"""Шесть этапов по умолчанию из ТЗ. Потом их правит администратор на странице «Настройки»."""
from django.db import migrations

DEFAULT_STAGES = [
    "Подготовка компонентов и печать корпусных деталей",
    "Пайка основных узлов",
    "Установка на раму",
    "Прошивка",
    "Тестирование (проверка работы электроники в программе)",
    "Монтаж",
]


def create_stages(apps, schema_editor):
    DefaultStage = apps.get_model("projects", "DefaultStage")
    if DefaultStage.objects.exists():
        return
    for i, name in enumerate(DEFAULT_STAGES, start=1):
        DefaultStage.objects.create(name=name, order=i)


class Migration(migrations.Migration):
    dependencies = [("projects", "0001_initial")]

    operations = [migrations.RunPython(create_stages, migrations.RunPython.noop)]
