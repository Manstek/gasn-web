"""Отделы инспекции. Коды и названия определены по запросам старой базы (SCHEMA.md, раздел 4а, п. 7)."""
from django.db import migrations

DEPARTMENTS = [
    (1, "Отдел жилищного назначения"),
    (2, "Отдел промышленного назначения"),
    (3, "Отдел гражданского назначения"),
    (4, "Отдел специального назначения"),
]


def create_departments(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    for code, name in DEPARTMENTS:
        Department.objects.update_or_create(code=code, defaults={"name": name})


def delete_departments(apps, schema_editor):
    apps.get_model("core", "Department").objects.filter(code__in=[c for c, _ in DEPARTMENTS]).delete()


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]
    operations = [migrations.RunPython(create_departments, delete_departments)]
