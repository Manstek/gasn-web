from django.db import migrations


def fill_program(apps, schema_editor):
    queryset = apps.get_model("inspections", "Inspection").objects.using(schema_editor.connection.alias)
    columns = {"program_event": "Текст", "program_subject": "ПредметПроверки1", "provided_documents": "ПредстДокум"}
    batch = []
    for check in queryset.exclude(legacy_source="").iterator(chunk_size=300):
        for field, name in columns.items():
            setattr(check, field, str(check.legacy_extra.get(name) or "").strip())
        batch.append(check)
        if len(batch) == 300:
            queryset.bulk_update(batch, columns)
            batch.clear()
    if batch:
        queryset.bulk_update(batch, columns)


class Migration(migrations.Migration):
    dependencies = [("inspections", "0008_inspection_program_event_inspection_program_subject_and_more")]

    operations = [migrations.RunPython(fill_program, migrations.RunPython.noop)]
