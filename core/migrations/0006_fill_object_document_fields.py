from django.db import migrations
from django.utils.dateparse import parse_date


TEXT_COLUMNS = {
    "assignment_number": ("НомПриказа", 100), "start_notice_number": ("НомИзвещНачало", 100),
    "notification_number": ("РегНомУведомл", 100), "project_code": ("РегНомПроектДок", 250),
    "project_author": ("ПроектРазработан", None), "other_characteristics": ("ПрочХарактер", None),
    "program_approver": ("ПрограммаУтверждена", 150), "program_endorser": ("ПрограммаЗавизирована", 150),
}
DATE_COLUMNS = {
    "assignment_date": "ДатаПриказа", "start_notice_date": "ДатаИзвещНачало", "notification_date": "ДатаУведомлен",
}


def fill_fields(apps, schema_editor):
    using = schema_editor.connection.alias
    objects = apps.get_model("core", "ConstructionObject").objects.using(using)
    inspectors = apps.get_model("core", "Inspector").objects.using(using)
    by_name = {}
    for inspector in inspectors.all():
        for name in {inspector.full_name, inspector.short_name, inspector.name_with_initials} - {""}:
            by_name.setdefault(name.strip().casefold(), []).append(inspector)
    batch = []
    fields = (*TEXT_COLUMNS, *DATE_COLUMNS, "program_approver_position", "program_endorser_position")
    for obj in objects.exclude(legacy_source="").iterator(chunk_size=300):
        extra = obj.legacy_extra
        for field, (column, size) in TEXT_COLUMNS.items():
            setattr(obj, field, str(extra.get(column) or "").strip()[:size])
        for field, column in DATE_COLUMNS.items():
            value = str(extra.get(column) or "").strip()[:10]
            try:
                setattr(obj, field, parse_date(value))
            except ValueError:
                pass
        if obj.assignment_number and not obj.assignment_date:
            obj.assignment_date = obj.case_started
        for field in ("program_approver", "program_endorser"):
            matches = {person.pk: person for person in by_name.get(getattr(obj, field).casefold(), [])}
            if len(matches) == 1:
                inspector = next(iter(matches.values()))
                setattr(obj, field, inspector.full_name)
                setattr(obj, field + "_position", inspector.position_full or inspector.position)
        batch.append(obj)
        if len(batch) == 300:
            objects.bulk_update(batch, fields)
            batch.clear()
    if batch:
        objects.bulk_update(batch, fields)


def grant_existing_group(apps, schema_editor):
    using = schema_editor.connection.alias
    groups = apps.get_model("auth", "Group").objects.using(using)
    group = groups.filter(name="Инспекторы").first()
    if group:
        content_type, _ = apps.get_model("contenttypes", "ContentType").objects.using(using).get_or_create(
            app_label="core", model="organization")
        for action in ("view", "add", "change"):
            permission, _ = apps.get_model("auth", "Permission").objects.using(using).get_or_create(
                content_type=content_type, codename=f"{action}_organization",
                defaults={"name": f"Can {action} организация"})
            group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0005_constructionobject_assignment_date_and_more"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(fill_fields, migrations.RunPython.noop),
        migrations.RunPython(grant_existing_group, migrations.RunPython.noop),
    ]
