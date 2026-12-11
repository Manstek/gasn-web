from django.db import migrations


def correct_program_events(apps, schema_editor):
    checks = apps.get_model("inspections", "Inspection").objects.using(schema_editor.connection.alias)
    batch = []
    for check in checks.exclude(legacy_source="").only("program_event", "legacy_extra").iterator(chunk_size=300):
        extra = check.legacy_extra
        previous = str(extra.get("Текст") or "").strip()
        event = str(extra.get("ПредметПроверки") or "").strip()
        if check.program_event == previous and previous != event:
            check.program_event = event
            batch.append(check)
        if len(batch) == 300:
            checks.bulk_update(batch, ["program_event"])
            batch.clear()
    if batch:
        checks.bulk_update(batch, ["program_event"])


class Migration(migrations.Migration):
    dependencies = [("inspections", "0009_fill_inspection_program_fields")]
    operations = [migrations.RunPython(correct_program_events, migrations.RunPython.noop)]
