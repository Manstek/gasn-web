from datetime import date, time
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.models import LegacyRecord
from core.test_legacy_inspections import InspectionDump
from inspections.models import AdminCase, Notice, PreventiveMeasure, Refusal, Suspension


class RegistryDump(InspectionDump):
    COLUMNS = {
        **InspectionDump.COLUMNS,
        "Основная": ["Код", "Исполнит", "КодПров", "Штраф", "ОплатаШтрафа", "ВремяПригл", "ВидНаказ"],
        "ОсновнаяЖС": ["Код", "Исполнит", "КодПров", "Штраф", "ОплатаШтрафа", "ВремяПригл", "ВидНаказ"],
        "Отказы": ["КодРкшения", "КодПров", "КодОбъекта", "Район", "НомРешен", "ДатаРеш"],
        "ОтказыЖС": ["КодРкшения", "КодПров", "КодОбъекта", "Район", "НомРешен", "ДатаРеш"],
        "ЖурналПриостановок": ["НомПП", "Код", "Район", "ДатаПриостСтр"],
        "ЖурналПриостановокЖС": ["НомПП", "Код", "Район", "ДатаПриостСтр", "ДатаПриказаОКонсерв"],
        "ЖурналРегИзвещ": ["Код", "Район", "Провер"],
        "ПМ": ["КодПМ", "Код", "Район", "Инспектор", "КодОрганиз", "ФомаПМ", "ДатаПровПМ"],
    }

    def __init__(self, root):
        super().__init__(root)
        self.rows["Основная"] = [
            {"Код": "9000", "Исполнит": "Иванов", "КодПров": "100", "Штраф": "0.0",
             "ВидНаказ": "Администратвиный штраф", "ВремяПригл": "1899-12-30 11:25:00.000"},
            {"Код": "10", "Исполнит": "Иванов", "КодПров": "102", "Штраф": "NaN"},
            {"Код": "55", "Исполнит": "Иванов"},
        ]
        self.rows["ОсновнаяЖС"] = [
            {"Код": "9000", "Исполнит": "Иванов", "КодПров": "101", "Штраф": "99.00", "ОплатаШтрафа": "9.20"},
            {"Код": "55", "Исполнит": "Иванов", "КодПров": "101"},
        ]
        self.rows["Отказы"] = [
            {"КодРкшения": "1", "КодПров": "101", "НомРешен": "1", "ДатаРеш": "2020-01-01"},
            {"КодРкшения": "2", "КодОбъекта": "10", "Район": "г. Елец", "НомРешен": "2"},
        ]
        self.rows["ОтказыЖС"] = [dict(self.rows["Отказы"][0])]
        self.rows["ЖурналПриостановок"] = [
            {"НомПП": "1", "Код": "10", "Район": "г.Елец", "ДатаПриостСтр": "2020-01-01"},
            {"НомПП": "2", "Код": "10", "Район": "г.Елец", "ДатаПриостСтр": "2020-01-01"},
            {"НомПП": "3", "Код": "10010", "Район": "г.Елец"},
        ]
        self.rows["ЖурналПриостановокЖС"] = [
            {"НомПП": "1", "Код": "10", "Район": "г.Елец", "ДатаПриостСтр": "2020-01-01",
             "ДатаПриказаОКонсерв": "2020-01-03"},
            {"НомПП": "2", "Код": "15", "Район": "г.Елец", "ДатаПриостСтр": "2020-02-01"},
        ]
        self.rows["ЖурналРегИзвещ"] = [{"Код": "10", "Район": "г.Елец", "Провер": "Иванов"}]
        self.rows["ПМ"] = [{"КодПМ": "1", "Код": "10", "Район": "г.Елец", "Инспектор": "Петров",
                            "КодОрганиз": "5", "ФомаПМ": "Выездная", "ДатаПровПМ": "2025-03-08"}]


class RegistryImportTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixture = RegistryDump(self.root / "dump")
        self.sequence = 0

    def run_import(self, **options):
        self.fixture.write()
        self.sequence += 1
        report = self.root / f"report-{self.sequence}.json"
        call_command("import_legacy", stage="registries", dump_dir=self.fixture.root, report=report,
                     verbosity=0, stdout=StringIO(), **options)
        return json.loads(report.read_text(encoding="utf-8"))

    def test_case_merge_preserves_zero_source_and_access_time(self):
        report = self.run_import()
        case = AdminCase.objects.get(legacy_key='["9000","Иванов"]')
        self.assertEqual(case.inspection.object.legacy_code, 10)
        self.assertEqual(case.fine, Decimal("0.00"))
        self.assertEqual(case.paid_amount, Decimal("9.20"))
        self.assertEqual(case.invitation_time, time(11, 25))
        self.assertEqual(case.punishment, AdminCase.Punishment.FINE)
        self.assertEqual(case.inspection.legacy_source, "main")
        self.assertEqual(AdminCase.objects.get(legacy_key='["55","Иванов"]').inspection.legacy_source, "js")
        skipped_parent = AdminCase.objects.get(legacy_key='["10","Иванов"]')
        self.assertIsNone(skipped_parent.inspection)
        self.assertIsNone(skipped_parent.fine)
        self.assertIn("registry_parent_inspection_skipped", report["event_summary"])
        self.assertIn("case_inspection_conflict", report["event_summary"])

    def test_refusal_with_same_old_number_and_different_actual_act_stays_separate(self):
        self.run_import()
        self.assertEqual(Refusal.objects.filter(number="1").count(), 2)
        self.assertEqual(set(Refusal.objects.filter(number="1").values_list("inspection__legacy_source", flat=True)),
                         {"main", "js"})
        self.assertEqual(Refusal.objects.get(number="2").object.legacy_code, 10)

    def test_journal_merges_one_event_and_retains_conflicting_or_unlinked_rows(self):
        report = self.run_import()
        self.assertEqual(Suspension.objects.get(legacy_key='["1"]').conservation_order_date, date(2020, 1, 3))
        self.assertEqual(Suspension.objects.filter(legacy_key='["2"]').count(), 2)
        self.assertIsNone(Suspension.objects.get(legacy_key='["3"]').object)
        self.assertEqual(report["tables"]["ЖурналПриостановокЖС"]["merged"], 1)
        self.assertEqual(Notice.objects.get().inspector.short_name, "Иванов")
        measure = PreventiveMeasure.objects.get()
        self.assertEqual(measure.organization.short_name, "Подрядчик")
        self.assertEqual(measure.conducted_date, date(2025, 3, 8))

    def test_dry_run_repeat_and_source_change(self):
        self.assertEqual(self.run_import(dry_run=True)["status"], "rolled_back")
        self.assertFalse(AdminCase.objects.exists())
        self.assertFalse(LegacyRecord.objects.exists())
        first = self.run_import()
        AdminCase.objects.filter(legacy_key='["55","Иванов"]').update(case_no="Ручная правка")
        repeat = self.run_import()
        self.assertEqual(first["model_counts"], repeat["model_counts"])
        self.assertEqual(AdminCase.objects.get(legacy_key='["55","Иванов"]').case_no, "Ручная правка")
        self.assertEqual(repeat["tables"]["ОсновнаяЖС"]["reused"], 2)
        self.fixture.rows["ОсновнаяЖС"][0]["Штраф"] = "100"
        with self.assertRaisesMessage(CommandError, "исходная строка изменилась"):
            self.run_import()
        self.assertEqual(AdminCase.objects.get(legacy_key='["9000","Иванов"]').fine, Decimal("0.00"))
