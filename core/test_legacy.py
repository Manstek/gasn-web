"""Проверки опасных развилок импорта, без включения реального дампа в репозиторий."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless

from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.legacy.reader import Dump, LegacyError, json_key
from core.models import (ConstructionObject, Expertise, Inspector, LegacyRecord, Organization,
                         OrganizationRepresentative, Permit)


class FixtureDump:
    """Малый снимок в том же файловом формате, что настоящий bcp."""
    COLUMNS = {
        "Районы": ["Район", "КодРайона"], "Классификатор": ["КодСтроит", "ВидСтроительства"],
        "ВидыНарушений": ["КодВидаНар", "ВидНаруш"], "РеестрОТ": ["Код", "НаимОТ"],
        "НормативнДокументы": ["НормДок"], "Нарушения": ["КодНаруш", "Наруш"],
        "Исполнители": ["rowguid", "Исполнит", "ИсполнитКоротк"],
        "Исполнители1": ["rowguid", "Исполнит", "ИсполнитКоротк"],
        "Организации": ["КодОрг", "ИмяЛицензианта"], "ОрганизацииЖС": ["КодОрг", "ИмяЛицензианта"],
        "Объекты": ["Код", "Район", "НаимОбъекта"], "ОбъектыЖС": ["Код", "Район", "НаимОбъекта"],
    }

    def __init__(self, root):
        self.root = root
        (root / "data").mkdir(parents=True)
        self.rows = {name: [] for name in self.COLUMNS}
        self.rows["Районы"] = [{"Район": "г.Елец", "КодРайона": "2"},
                               {"Район": "г.Липецк", "КодРайона": "1"}]
        self.rows["Классификатор"] = [{"КодСтроит": "1", "ВидСтроительства": "Жилищное строительство"}]
        self.rows["Исполнители"] = [{"rowguid": "current", "Исполнит": "Иванов Иван Иванович",
                                      "ИсполнитКоротк": "Иванов"}]
        self.rows["Исполнители1"] = [{"rowguid": "old", "Исполнит": "Иванов Иван Иванович",
                                       "ИсполнитКоротк": "Иванов старый"},
                                      {"rowguid": "retired", "Исполнит": "Петров Петр Петрович",
                                       "ИсполнитКоротк": "Петров"}]
        self.rows["Организации"] = [{"КодОрг": "5", "ИмяЛицензианта": "Подрядчик", "ИНН": None,
                                      "Представит1": "Иванова"}]
        self.rows["ОрганизацииЖС"] = [{"КодОрг": "5", "ИмяЛицензианта": "Старое название",
                                        "ИНН": "1234567890", "Представит1": "Иванова", "ТелПредстав1": "123"},
                                       {"КодОрг": "6", "ИмяЛицензианта": "Застройщик ЖС"}]
        self.rows["Объекты"] = [{"Код": "10", "Район": "г.Елец", "НаимОбъекта": "Жилой дом по ул. Мира",
                                  "КодПод": "5", "Инспектор": "Иванов", "НачСтр": "1979-12-31 00:00:00.000",
                                  "НомРазр3": "Р-3", "РазрПролДо3": "2033-01-01 00:00:00.000",
                                  "СрокДейстрРазр4": "2034-01-01 00:00:00.000", "РазрВыдано4": "Город",
                                  "Экспертиза": "Заключение №1", "ОтметкаОСписании": "0"}]
        self.rows["ОбъектыЖС"] = [{"Код": "10", "Район": "Г. Елец", "НаимОбъекта": "Жилой дом по ул. Мира",
                                    "АдресОбъекта": "ул. Мира, 1", "КодЗастр": "6", "НомРазр3": "Р-3",
                                    "РазрешенВыдано3": "Область", "Экспертиза": "Заключение №1",
                                    "ЭкспертизаВыдана": "Эксперт", "ОтметкаОСписании": "1"}]
        self.paths = {}

    def write(self):
        for number, (name, required) in enumerate(self.COLUMNS.items(), 1):
            columns = list(dict.fromkeys(required + [key for row in self.rows[name] for key in row]))
            stem = f"T{number:04}"
            descriptor = self.root / "data" / f"{stem}.cols"
            descriptor.write_text("\r\n".join([f"dbo.{name}", *columns]) + "\r\n", encoding="utf-16", newline="")
            data = "".join("|^|".join("" if row.get(c) is None else "\0" if row[c] == "" else row[c]
                                      for c in columns) + "|$|\r\n" for row in self.rows[name])
            path = self.root / "data" / f"{stem}_001.dat"
            path.write_text(data, encoding="utf-16", newline="")
            self.paths[name] = path


class ReaderTests(SimpleTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.fixture = FixtureDump(Path(self.temp.name))

    def test_unicode_multiline_null_and_multiple_parts(self):
        self.fixture.rows["Организации"] = [{"КодОрг": "1", "ИмяЛицензианта": "Название\r\nсо строкой",
                                              "ИНН": None, "Прочее": ""}]
        self.fixture.write()
        path = self.fixture.paths["Организации"]
        path.with_name(path.name.replace("001", "002")).write_text(
            "2|^|Другая|^||^|\0|$|\r\n", encoding="utf-16", newline="")
        rows = Dump(self.fixture.root).rows("Организации")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["ИмяЛицензианта"], "Название\r\nсо строкой")
        self.assertIsNone(rows[0]["ИНН"])
        self.assertEqual(rows[0]["Прочее"], "")

    def test_rejects_wrong_field_count_and_truncated_record(self):
        self.fixture.write()
        path = self.fixture.paths["Районы"]
        for data in ["Елец|$|\r\n", "Елец|^|2"]:
            path.write_text(data, encoding="utf-16", newline="")
            with self.assertRaises(LegacyError):
                Dump(self.fixture.root).rows("Районы")

    def test_rejects_embedded_nul(self):
        self.fixture.write()
        self.fixture.paths["Районы"].write_text("г.Е\0лец|^|2|$|\r\n", encoding="utf-16", newline="")
        with self.assertRaisesMessage(LegacyError, "NUL"):
            Dump(self.fixture.root).rows("Районы")

    def test_missing_part_and_row_count_mismatch(self):
        self.fixture.write()
        path = self.fixture.paths["Районы"]
        third = path.with_name(path.stem.rsplit("_", 1)[0] + "_003.dat")
        third.write_text("", encoding="utf-16")
        with self.assertRaisesMessage(LegacyError, "номера частей"):
            Dump(self.fixture.root).rows("Районы")
        third.unlink()
        path.with_suffix(".log").write_text("3 rows copied.\n", encoding="ascii")
        with self.assertRaisesMessage(LegacyError, "итогом журнала bcp"):
            Dump(self.fixture.root).rows("Районы")


class ImportTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = FixtureDump(self.root / "dump")
        self.sequence = 0

    def run_import(self, **options):
        self.fixture.write()
        self.sequence += 1
        path = self.root / f"report-{self.sequence}.json"
        with redirect_stdout(io.StringIO()):
            call_command("import_legacy", dump_dir=self.fixture.root, report=path, verbosity=0, **options)
        return json.loads(path.read_text(encoding="utf-8"))

    def test_source_aliases_filling_children_and_roles(self):
        report = self.run_import()
        obj = ConstructionObject.objects.get()
        self.assertEqual(obj.address, "ул. Мира, 1")
        self.assertEqual(obj.developer.short_name, "Застройщик ЖС")
        self.assertEqual(obj.contractor.short_name, "Подрядчик")
        self.assertEqual(obj.contractor.inn, "1234567890")
        self.assertTrue(obj.contractor.is_contractor)
        self.assertTrue(obj.developer.is_developer)
        self.assertFalse(obj.is_written_off)  # явный 0 основной базы не заменяется на 1 из ЖС
        self.assertFalse(obj.is_archived)
        self.assertIsNone(obj.start_date)
        self.assertEqual(obj.permits.get(seq=3).extended_until.year, 2033)
        self.assertEqual(obj.permits.get(seq=3).issued_by, "Область")
        self.assertEqual(obj.permits.get(seq=4).valid_until.year, 2034)
        self.assertEqual(obj.permits.get(seq=4).issued_by, "Город")
        self.assertEqual(Expertise.objects.count(), 1)
        self.assertEqual(Expertise.objects.get().issued_by, "Эксперт")
        self.assertEqual(OrganizationRepresentative.objects.count(), 1)
        self.assertEqual(OrganizationRepresentative.objects.get().phone, "123")
        self.assertEqual(LegacyRecord.objects.filter(content_type__model="constructionobject").count(), 2)
        self.assertEqual(report["tables"]["ОбъектыЖС"]["merged"], 1)
        self.assertTrue(any(e["reason"] == "invalid_date" for e in report["events"]))
        self.assertEqual(Inspector.objects.count(), 2)
        self.assertTrue(Inspector.objects.get(short_name="Иванов").is_active)
        self.assertFalse(Inspector.objects.get(short_name="Петров").is_active)

    def test_different_objects_with_same_key_stay_separate(self):
        self.fixture.rows["ОбъектыЖС"][0]["НаимОбъекта"] = "Кабельная сеть"
        report = self.run_import()
        self.assertEqual(ConstructionObject.objects.count(), 2)
        self.assertTrue(LegacyRecord.objects.get(table="ОбъектыЖС").needs_review)
        self.assertEqual(report["tables"]["ОбъектыЖС"]["created"], 1)

    def test_same_code_in_different_districts_stays_separate(self):
        self.fixture.rows["Объекты"].append({"Код": "10", "Район": "г.Липецк", "НаимОбъекта": "Другой дом"})
        self.run_import()
        self.assertEqual(ConstructionObject.objects.count(), 2)

    def test_repeated_import_preserves_edits_and_does_not_duplicate(self):
        self.run_import()
        obj = ConstructionObject.objects.get()
        obj.name = "Исправлено в новой системе"
        obj.save()
        counts = {model: model.objects.count() for model in
                  (ConstructionObject, Organization, Inspector, LegacyRecord, Permit, Expertise, OrganizationRepresentative)}
        report = self.run_import()
        obj.refresh_from_db()
        self.assertEqual(obj.name, "Исправлено в новой системе")
        self.assertEqual(counts, {model: model.objects.count() for model in counts})
        self.assertEqual(report["tables"]["ОбъектыЖС"]["reused"], 1)

    def test_changed_source_aborts_without_overwriting(self):
        self.run_import()
        before = LegacyRecord.objects.count()
        self.fixture.rows["Организации"].append({"КодОрг": "7", "ИмяЛицензианта": "Новая"})
        self.fixture.rows["Объекты"][0]["НаимОбъекта"] = "Изменение снимка"
        with self.assertRaisesMessage(CommandError, "исходная строка изменилась"):
            self.run_import()
        self.assertEqual(LegacyRecord.objects.count(), before)
        self.assertFalse(Organization.objects.filter(short_name="Новая").exists())

    def test_dry_run_rolls_back_everything(self):
        report = self.run_import(dry_run=True)
        self.assertEqual(report["status"], "rolled_back")
        self.assertEqual(LegacyRecord.objects.count(), 0)
        self.assertEqual(ConstructionObject.objects.count(), 0)

    def test_duplicate_source_keys_rollback(self):
        self.fixture.rows["Организации"].append(dict(self.fixture.rows["Организации"][0]))
        with self.assertRaisesMessage(CommandError, "повтор исходного ключа"):
            self.run_import()
        self.assertEqual(LegacyRecord.objects.count(), 0)

    def test_unknown_department_and_missing_organization_are_reported(self):
        self.fixture.rows["Объекты"][0].update({"КодОтдела": "41", "КодПод": "999"})
        report = self.run_import()
        obj = ConstructionObject.objects.get()
        self.assertIsNone(obj.department)
        self.assertIsNone(obj.contractor)
        reasons = {e["reason"] for e in report["events"]}
        self.assertIn("unknown_department", reasons)
        self.assertIn("unresolved_organization", reasons)

    def test_unlisted_inspector_has_provenance_and_non_names_stay_empty(self):
        self.fixture.rows["Объекты"][0]["Инспектор"] = "Сидоров"
        self.fixture.rows["ОбъектыЖС"] = []
        self.run_import()
        inspector = ConstructionObject.objects.get().inspector
        self.assertFalse(inspector.is_active)
        self.assertEqual(LegacyRecord.objects.get(table="ИнспекторыВнеСправочника").object_id, inspector.pk)
        self.fixture.rows["Объекты"].extend([
            {"Код": "11", "Район": "г.Елец", "НаимОбъекта": "Дом 11", "Инспектор": "Сидоров"},
            {"Код": "12", "Район": "г.Елец", "НаимОбъекта": "Дом 12", "Инспектор": "факт ввода"}])
        self.run_import()
        self.assertEqual(Inspector.objects.filter(full_name="Сидоров").count(), 1)
        self.assertIsNone(ConstructionObject.objects.get(legacy_code=12).inspector)

    def test_initials_resolve(self):
        self.fixture.rows["Объекты"][0]["Инспектор"] = "Иванов И.И."
        self.run_import()
        self.assertEqual(ConstructionObject.objects.get().inspector.full_name, "Иванов Иван Иванович")

    def test_unlisted_inspector_from_js_keeps_origin(self):
        self.fixture.rows["ОбъектыЖС"] = [{"Код": "15", "Район": "г.Елец", "НаимОбъекта": "Школа",
                                            "Инспектор": "Сидоров"}]
        self.run_import()
        self.assertEqual(ConstructionObject.objects.get(legacy_code=15).inspector.legacy_source, "js")

    def test_explicit_inspector_mapping_and_ignored_text(self):
        self.fixture.rows["Объекты"][0]["Инспектор"] = "Старая подпись"
        mapping = self.root / "inspectors.json"
        mapping.write_text(json.dumps({"Старая подпись": "Иванов Иван Иванович"}, ensure_ascii=False), encoding="utf-8")
        self.run_import(inspector_map=mapping)
        self.assertEqual(ConstructionObject.objects.get().inspector.full_name, "Иванов Иван Иванович")
        self.fixture.rows["Объекты"].append({"Код": "11", "Район": "г.Елец", "НаимОбъекта": "Дом 11",
                                             "Инспектор": "Служебная отметка"})
        mapping.write_text(json.dumps({"Служебная отметка": None}), encoding="utf-8")
        self.run_import(inspector_map=mapping)
        self.assertIsNone(ConstructionObject.objects.get(legacy_code=11).inspector)

    def test_invalid_mapping_aborts(self):
        self.fixture.rows["Объекты"][0]["Инспектор"] = "Непонятно"
        mapping = self.root / "inspectors.json"
        mapping.write_text(json.dumps({"Непонятно": "Нет в справочнике"}), encoding="utf-8")
        with self.assertRaisesMessage(CommandError, "ФИО в inspector-map"):
            self.run_import(inspector_map=mapping)
        self.assertEqual(LegacyRecord.objects.count(), 0)

    def test_inn_with_kpp_and_ambiguous_values_keep_original(self):
        self.fixture.rows["Организации"][0]["ИНН"] = "ИНН 1234567890 КПП 123456789"
        self.fixture.rows["ОрганизацииЖС"].append({"КодОрг": "7", "ИмяЛицензианта": "Два ИНН",
                                                  "ИНН": "1234567890, 9876543210"})
        report = self.run_import()
        self.assertEqual(Organization.objects.get(short_name="Подрядчик").inn, "1234567890")
        self.assertEqual(Organization.objects.get(short_name="Два ИНН").inn, "")
        original = LegacyRecord.objects.get(table="Организации", key=json_key("5"))
        self.assertEqual(original.source_data["ИНН"], "ИНН 1234567890 КПП 123456789")
        self.assertIn("invalid_or_ambiguous_inn", report["event_summary"])

    @skipUnless(connection.vendor == "postgresql", "Проверка блокировки PostgreSQL")
    def test_parallel_import_lock(self):
        holder = connection.copy()
        try:
            with holder.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_lock(%s)", [724192086])
            with self.assertRaisesMessage(CommandError, "уже выполняется"):
                self.run_import()
        finally:
            with holder.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [724192086])
            holder.close()
        self.assertEqual(LegacyRecord.objects.count(), 0)

    def test_long_text_rejected_without_silent_truncation(self):
        self.fixture.rows["Организации"][0]["ИмяЛицензианта"] = "Я" * 256
        with self.assertRaises(CommandError):
            self.run_import()
        self.assertEqual(LegacyRecord.objects.count(), 0)

    def test_deleted_imported_target_is_detected(self):
        self.run_import()
        ConstructionObject.objects.all().delete()
        with self.assertRaisesMessage(CommandError, "ранее импортированная запись удалена"):
            self.run_import()

    def test_refuses_report_inside_dump_and_existing_report(self):
        with self.assertRaisesMessage(CommandError, "внутрь исходного дампа"):
            call_command("import_legacy", dump_dir=self.fixture.root, report=self.fixture.root / "report.json")
        report = self.root / "existing.json"
        report.write_text("do not overwrite", encoding="utf-8")
        with self.assertRaisesMessage(CommandError, "уже существует"):
            call_command("import_legacy", dump_dir=self.fixture.root, report=report)
        self.assertEqual(report.read_text(), "do not overwrite")

    def test_provenance_admin_opens_and_links_target(self):
        self.run_import()
        user = get_user_model().objects.create_superuser("reviewer", "reviewer@example.com", "password")
        self.client.force_login(user)
        record = LegacyRecord.objects.filter(table="Объекты").get()
        self.assertEqual(self.client.get(reverse("admin:core_legacyrecord_change", args=[record.pk])).status_code, 200)
        response = self.client.get(reverse("admin:core_legacyrecord_changelist"))
        self.assertContains(response, reverse("admin:core_constructionobject_change", args=[record.object_id]))
