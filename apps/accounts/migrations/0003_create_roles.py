"""Создаёт три роли портала (группы Django)."""
from django.db import migrations

ROLE_NAMES = ["Администратор", "Руководитель", "Сборщик"]


def create_roles(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for name in ROLE_NAMES:
        Group.objects.get_or_create(name=name)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_user_fields_invitation_reset_link"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    # Обратно группы не удаляем: на них могут ссылаться пользователи.
    operations = [migrations.RunPython(create_roles, migrations.RunPython.noop)]
