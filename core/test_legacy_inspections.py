"""Развилки второй очереди на малом снимке: никаких реальных данных в Git."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import ConstructionObject, Inspector, LegacyRecord, LegacySkip
from core.test_legacy import FixtureDump
from inspections.models import Inspection, InspectionInspector, InspectionParticipant, Violation


class InspectionDump(FixtureDump):
    COLUMNS = {**FixtureDump.COLUMNS,
               "Акты": ["КодПров", "Код", "Район", "ДатаПроверки"],
               "АктыЖС": ["КодПров", "Код", "Район", "ДатаПроверки"],
               "ТаблНаруш": ["КодНаруш", "КодПров", "Наруш"],
               "ТаблНарушЖС": ["КодНаруш", "КодПров", "Наруш"]}

    def __init__(self, root):
        super().__init__(root)
        self.rows["ОбъектыЖС"].append({"Код": "15", "Район": "г.Елец", "НаимОбъекта": "Школа"})
        self.rows["Акты"] = [
            self.act("100", "10", "2015-01-01 09:30:00.000", ФИОПровер="Иванов Иван Иванович",
                     Провер2="Петров П.П.", Присутств1="Представитель", ДолжнПрисутст1="Директор",
                     Подрядчик3="Сотрудник", ДолжнПодрядчика3="Прораб", НомерАктаПод="Р-1", ПриказПод="Приказ 1",
                     НомерАктаЗак="З-1", КодЕРКНМЗак="КНМ-1", ВидПров="программная выездная", НомАкта="1"),
            self.act("101", "10010", "2025-03-04 10:00:00.000", ФИОПровер="Иванов И.И."),
            self.act("102", "9999", "2015-12-31 23:59:00.000"),
            self.act("103", "9999", "2016-01-01 00:00:00.000"),
            self.act("104", "9999", None),
            self.act("105", "10", None),
        ]
        self.rows["АктыЖС"] = [
            self.act("100", "10", "2015-01-01 00:00:00.000", ФИОПровер="Петров Петр Петрович"),
            self.act("101", "10", "2024-03-04 10:00:00.000"),
            self.act("106", "15", "2010-02-03 00:00:00.000"),
        ]
        self.rows["ТаблНаруш"] = [
            {"КодНаруш": "1", "КодПров": "100", "Наруш": "Нарушение А", "СрокИсполнен": "2033-01-01 00:00:00.000"},
            {"КодНаруш": "2", "КодПров": "101", "Наруш": "Нарушение Б"},
            {"КодНаруш": "3", "КодПров": "102", "Наруш": "Старый акт без объекта"},
            {"КодНаруш": "4", "КодПров": "106", "Наруш": "Проверка найдена в ЖС"},
            {"КодНаруш": "5", "КодПров": "777", "Наруш": "Нет проверки"},
            {"КодНаруш": "6", "КодПров": None, "Наруш": "Нет кода проверки"},
            {"КодНаруш": "7", "КодПров": "103", "Наруш": ""},
        ]
        self.rows["ТаблНарушЖС"] = [
            {"КодНаруш": "1001", "КодПров": "100", "Наруш": "Нарушение А"},
            {"КодНаруш": "1002", "КодПров": "101", "Наруш": "Нарушение Б"},
            {"КодНаруш": "1003", "КодПров": "106", "Наруш": "Нарушение В"},
        ]

    @staticmethod
    def act(code, obj, date, **values):
        return {"КодПров": code, "Код": obj, "Район": "г.Елец", "ДатаПроверки": date, **values}


class InspectionImportTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = InspectionDump(self.root / "dump")
        self.sequence = 0

    def run_import(self, **options):
        self.fixture.write()
        self.sequence += 1
        path = self.root / f"report-{self.sequence}.json"
        with redirect_stdout(io.StringIO()):
            call_command("import_legacy", dump_dir=self.fixture.root, stage="inspections", report=path,
                         verbosity=0, **options)
        return json.loads(path.read_text(encoding="utf-8"))

    def act(self, code, source="main"):
        return Inspection.objects.get(legacy_key=json.dumps([code], separators=(",", ":")), legacy_source=source)

    def test_offsets_cutoff_merging_and_source_scoped_violations(self):
        report = self.run_import()
        self.assertEqual(Inspection.objects.count(), 6)
        self.assertEqual(Violation.objects.count(), 6)
        self.assertEqual(self.act("101").legacy_code_offset, 10000)
        self.assertIsNotNone(self.act("100").object)  # привязанный акт до 2016 сохраняется
        self.assertIsNone(self.act("103").object)  # дата ровно 2016 сохраняется
        self.assertIsNone(self.act("105").date_start)  # привязанный акт без даты сохраняется
        self.assertEqual(LegacySkip.objects.filter(table="Акты").count(), 2)
        self.assertEqual(LegacySkip.objects.filter(table="ТаблНаруш").count(), 3)
        self.assertEqual(report["tables"]["АктыЖС"]["merged"], 1)
        self.assertEqual(report["tables"]["ТаблНарушЖС"]["merged"], 1)
        self.assertEqual(timezone.localtime(self.act("100").date_start).hour, 9)
        self.assertEqual(self.act("100").date_start.minute, 30)
        self.assertEqual(self.act("100").kind, "program")
        self.assertEqual(self.act("100").form, "onsite")
        duplicate = Violation.objects.filter(text="Нарушение Б")
        self.assertEqual(duplicate.count(), 2)
        self.assertEqual(len(set(duplicate.values_list("inspection_id", flat=True))), 2)
        recovered = Violation.objects.get(text="Проверка найдена в ЖС")
        self.assertEqual(recovered.inspection, self.act("106", "js"))
        self.assertEqual(Violation.objects.get(text="Нарушение А").deadline.year, 2033)
        self.assertEqual(LegacySkip.objects.get(table="Акты", reason="orphan_inspection_before_2016").source_data["Код"], "9999")

    def test_people_order_participants_and_party_metadata(self):
        self.run_import()
        act = self.act("100")
        self.assertEqual(list(act.inspector_links.values_list("seq", flat=True)), [1, 2])
        self.assertEqual([o.full_name for o in act.inspectors.order_by("inspectioninspector__seq")],
                         ["Иванов Иван Иванович", "Петров Петр Петрович"])
        self.assertEqual(act.participants.get(seq=1).full_name, "Представитель")
        self.assertEqual(act.participants.get(seq=6).role, "contractor")
        self.assertEqual(act.participants.get(seq=11).organization, act.object.contractor)
        self.assertEqual(act.participants.get(seq=11).act_number, "Р-1")
        self.assertEqual(act.participants.get(seq=10).erknm_code, "КНМ-1")

    def test_same_raw_object_key_with_different_resolved_objects_does_not_merge(self):
        self.fixture.rows["ОбъектыЖС"][0]["НаимОбъекта"] = "Кабельная линия"
        self.run_import()
        self.assertNotEqual(self.act("100").object_id, self.act("100", "js").object_id)
        self.assertEqual(Violation.objects.filter(text="Нарушение А").count(), 2)

    def test_same_day_different_object_preserves_both_acts(self):
        self.fixture.rows["АктыЖС"][0]["Код"] = "15"
        self.run_import()
        self.assertEqual(Inspection.objects.filter(legacy_key='["100"]').count(), 2)

    def test_two_orphans_with_same_date_do_not_merge(self):
        self.fixture.rows["АктыЖС"].append(self.fixture.act("103", "9999", "2016-01-01 00:00:00.000"))
        self.run_import()
        self.assertEqual(Inspection.objects.filter(legacy_key='["103"]').count(), 2)

    def test_complete_text_is_used_for_deduplication(self):
        self.fixture.rows["ТаблНаруш"][0]["Наруш"] = "А" * 100 + "основное"
        self.fixture.rows["ТаблНарушЖС"][0]["Наруш"] = "А" * 100 + "другое"
        self.run_import()
        self.assertEqual(self.act("100").violations.count(), 2)

    def test_empty_violation_text_does_not_collapse_unrelated_rows(self):
        self.fixture.rows["ТаблНаруш"].append({"КодНаруш": "8", "КодПров": "103", "Наруш": ""})
        self.fixture.rows["ТаблНарушЖС"].append({"КодНаруш": "1004", "КодПров": "103", "Наруш": ""})
        self.run_import()
        self.assertEqual(self.act("103").violations.count(), 3)

    def test_own_skipped_parent_does_not_fall_back_to_unrelated_js_act(self):
        self.fixture.rows["АктыЖС"].append(self.fixture.act("102", "15", "2010-01-01 00:00:00.000"))
        self.run_import()
        self.assertFalse(Violation.objects.filter(text="Старый акт без объекта").exists())
        self.assertTrue(LegacySkip.objects.filter(table="ТаблНаруш", key='["3"]', reason="parent_inspection_skipped").exists())

    def test_multiple_names_without_commas_and_unknown_full_name(self):
        self.fixture.rows["Акты"][0]["ФИОПровер"] = "Иванов И. И. Петров П.П."
        self.fixture.rows["Акты"][0]["Провер2"] = "Сидоров С.С."
        self.fixture.rows["Акты"][1]["ФИОПровер"] = "Сидоров Сергей Сергеевич"
        self.run_import()
        people = list(self.act("100").inspector_links.order_by("seq").values_list("inspector__full_name", flat=True))
        self.assertEqual(people, ["Иванов Иван Иванович", "Петров Петр Петрович", "Сидоров Сергей Сергеевич"])
        self.assertEqual(Inspector.objects.filter(full_name="Сидоров Сергей Сергеевич").count(), 1)
        self.assertFalse(Inspector.objects.get(full_name="Сидоров Сергей Сергеевич").is_active)

    def test_non_person_text_not_added_as_inspector(self):
        self.fixture.rows["Акты"][0]["Провер2"] = "от 11.08.2008 № 854"
        self.run_import()
        self.assertFalse(Inspector.objects.filter(full_name__contains="854").exists())
        self.assertEqual(self.act("100").inspectors.count(), 1)

    def test_dry_run_rolls_back_core_and_inspections(self):
        report = self.run_import(dry_run=True)
        self.assertEqual(report["status"], "rolled_back")
        self.assertFalse(ConstructionObject.objects.exists())
        self.assertFalse(Inspection.objects.exists())
        self.assertFalse(LegacyRecord.objects.exists())
        self.assertFalse(LegacySkip.objects.exists())

    def test_repeat_preserves_edits_and_counts_including_skips_and_children(self):
        self.run_import()
        act = self.act("100")
        act.text = "Правка инспектора в новой системе"
        act.save()
        models = (Inspection, Violation, InspectionInspector, InspectionParticipant, LegacyRecord, LegacySkip, Inspector)
        counts = {m: m.objects.count() for m in models}
        report = self.run_import()
        self.assertEqual(counts, {m: m.objects.count() for m in models})
        act.refresh_from_db()
        self.assertEqual(act.text, "Правка инспектора в новой системе")
        self.assertEqual(report["tables"]["Акты"]["skipped_reused"], 2)

    def test_changed_skipped_source_aborts_atomically(self):
        self.run_import()
        before = Inspection.objects.count()
        self.fixture.rows["Акты"].insert(0, self.fixture.act("200", "10", "2025-01-01 00:00:00.000"))
        self.fixture.rows["Акты"][3]["Код"] = "8888"
        with self.assertRaisesMessage(CommandError, "пропущенная исходная строка изменилась"):
            self.run_import()
        self.assertEqual(Inspection.objects.count(), before)

    def test_ambiguous_offsets_not_assigned_arbitrarily(self):
        self.fixture.rows["Объекты"].append({"Код": "10010", "Район": "г.Елец", "НаимОбъекта": "Завод"})
        self.fixture.rows["Акты"][1]["Код"] = "20010"
        report = self.run_import()
        self.assertIsNone(self.act("101").object_id)
        self.assertIn("ambiguous_object_offset", report["event_summary"])

    def test_invalid_date_does_not_pass_orphan_cutoff_and_linked_act_survives(self):
        self.fixture.rows["Акты"][3]["ДатаПроверки"] = "2915-01-01 00:00:00.000"
        self.fixture.rows["Акты"][0]["ДатаПроверки"] = "1900-01-01 00:00:00.000"
        self.run_import()
        self.assertFalse(Inspection.objects.filter(legacy_key='["103"]').exists())
        self.assertIsNone(self.act("100").date_start)

    def test_long_historical_participant_text_is_not_truncated(self):
        self.fixture.rows["Акты"][0]["ФИОСтроит"] = "Я" * 272
        self.run_import()
        self.assertEqual(len(self.act("100").participants.get(seq=17).full_name), 272)

    def test_conflicting_form_is_left_blank_and_marked_for_review(self):
        self.fixture.rows["Акты"][0].update({"ВидКНМ": "Выездная проверка", "ВидПров": "внепрограммная документарная"})
        report = self.run_import()
        self.assertEqual(self.act("100").form, "")
        self.assertEqual(self.act("100").knm_type, "Выездная проверка")
        self.assertIn("conflicting_inspection_form", report["event_summary"])
        self.assertTrue(LegacyRecord.objects.get(table="Акты", key='["100"]').needs_review)

    def test_document_aliases_and_free_text_fallback(self):
        self.fixture.rows["НормативнДокументы"] = [{"НормДок": "3.03.01-87", "НаимНормДок": "СНиП",
                                                     "ПолнНаименован": "Несущие конструкции"}]
        self.fixture.rows["ТаблНаруш"][0]["НормДок"] = "СНиП 3.03.01-87"
        self.fixture.rows["ТаблНаруш"][1]["НормДок"] = "Проект объекта, лист 10"
        report = self.run_import()
        self.assertEqual(Violation.objects.get(text="Нарушение А").normative_doc.code, "3.03.01-87")
        free = Violation.objects.get(text="Нарушение Б", legacy_source="main")
        self.assertEqual(free.normative_doc_text, "Проект объекта, лист 10")
        self.assertIsNone(free.normative_doc)
        self.assertFalse(LegacyRecord.objects.get(table="ТаблНаруш", key='["2"]').needs_review)
        self.assertIn("normative_reference_kept_as_text", report["event_summary"])

    def test_ambiguous_name_typo_does_not_pick_a_person(self):
        self.fixture.rows["Исполнители"].append({"rowguid": "another", "Исполнит": "Иванов Иван Ивановичь",
                                                 "ИсполнитКоротк": "Иванов-2"})
        self.fixture.rows["Акты"][0]["ФИОПровер"] = "Иванов Иван Ивановичъ"
        report = self.run_import()
        self.assertIn("ambiguous_inspector_typo", report["event_summary"])
        self.assertFalse(Inspector.objects.filter(full_name="Иванов Иван Ивановичъ").exists())
        self.assertEqual(self.act("100").inspectors.count(), 1)  # только второй проверяющий Петров

    def test_undated_acts_with_changed_common_fields_do_not_merge(self):
        self.fixture.rows["АктыЖС"].append(self.fixture.act("105", "10", None, ВидПров="итоговая"))
        self.fixture.rows["Акты"][5]["ВидПров"] = "программная"
        self.run_import()
        self.assertEqual(Inspection.objects.filter(legacy_key='["105"]').count(), 2)

    def test_deleted_imported_act_is_detected(self):
        self.run_import()
        self.act("100").delete()
        with self.assertRaisesMessage(CommandError, "ранее импортированная запись удалена"):
            self.run_import()

    def test_imported_and_skipped_outcomes_cannot_coexist(self):
        self.run_import()
        record = LegacyRecord.objects.get(table="Акты", key='["100"]')
        LegacySkip.objects.create(table=record.table, key=record.key, source_data=record.source_data,
                                  fingerprint=record.fingerprint, reason="inspection_not_found")
        with self.assertRaisesMessage(CommandError, "одновременно"):
            self.run_import()

    def test_skip_admin_opens(self):
        self.run_import()
        self.client.force_login(get_user_model().objects.create_superuser("reviewer", "r@example.com", "password"))
        record = LegacySkip.objects.first()
        self.assertEqual(self.client.get(reverse("admin:core_legacyskip_change", args=[record.pk])).status_code, 200)
