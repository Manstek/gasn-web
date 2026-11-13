from datetime import date
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.legacy.reader import Dump, LegacyError
from core.models import LegacyRecord
from core.test_legacy_registries import RegistryDump
from correspondence.models import IncomingLetter, LetterTemplate, OutgoingLetter, TextTemplate


class CorrespondenceDump(RegistryDump):
    COLUMNS = {
        **RegistryDump.COLUMNS,
        "ВходПисьма": ["КодВходПисьма", "ВходПисьм", "ДатаВходПисьмаРег", "rowguid"],
        "ВходПисьмаЖС": ["КодВходПисьма", "ВходПисьм", "ДатаВходПисьмаРег", "rowguid"],
        "Письма": ["ИсходПисьмо", "Дата", "ВходПисьм", "ДатаВходПисьмаРег", "Текст", "Очем"],
        "ПисьмаЖС": ["ИсходПисьмо", "Дата", "ВходПисьм", "ДатаВходПисьмаРег", "Текст", "Очем"],
        "ТекстПисьма": ["КодТекста", "Текст", "Уважаем", "Приложен"],
        "ПредметПроверки1": ["Код", "ПредметПроверки1"],
        "ПереченьДокументов": ["Код", "ПредметПроверки1"],
    }

    def __init__(self, root):
        super().__init__(root)
        self.rows["ВходПисьма"] = [
            self.incoming("1", "A", "2020-01-01", "guid-1"),
            self.incoming("2", "A", "2021-01-01", "guid-2"),
            self.incoming("3", "B", "2020-01-01", "guid-3"),
            self.incoming("4", "B", "2020-01-01", "guid-4"),
        ]
        self.rows["ВходПисьмаЖС"] = [
            {**self.rows["ВходПисьма"][0], "Резолюц": "К исполнению"},
            self.incoming("2", "A", "2019-01-01", "other-guid"),
            self.incoming("5", "C", "2020-01-01", "guid-5"),
        ]
        self.rows["Письма"] = [
            self.outgoing("1", "A", "2021-01-01", Текст="Начало\0\r\nконец", Код="10", Район="г.Елец"),
            self.outgoing("2", "A", None),
            self.outgoing("3", "B", "2020-01-01"),
            self.outgoing("4", "C", "2020-01-01"),
            self.outgoing("5", "C", "2021-01-01"),
            self.outgoing("6", None, None),
            self.outgoing("7", "A", None),
        ]
        self.rows["ПисьмаЖС"] = [
            self.outgoing("1", "A", "2021-01-01", Текст="Из ЖС", Очем="Дополнение"),
            self.outgoing("6", "A", "2019-01-01"),
            self.outgoing("7", "C", "2020-01-01"),
            self.outgoing("8", "A", "2019-01-01"),
        ]
        self.rows["ТекстПисьма"] = [{"КодТекста": "1", "Текст": "  Текст\r\n", "Приложен": "На двух листах"}]
        self.rows["ПредметПроверки1"] = [{"Код": "1", "ПредметПроверки1": "Предмет проверки"}]
        self.rows["ПереченьДокументов"] = [{"Код": "1", "ПредметПроверки1": "Перечень документов"}]

    @staticmethod
    def incoming(code, number, reg_date, guid):
        return {"КодВходПисьма": code, "ВходПисьм": number, "ДатаВходПисьмаРег": reg_date, "rowguid": guid}

    @staticmethod
    def outgoing(number, ref, reg_date, **values):
        return {"ИсходПисьмо": number, "Дата": "2022-01-01", "ВходПисьм": ref,
                "ДатаВходПисьмаРег": reg_date, **values}


class CorrespondenceImportTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixture = CorrespondenceDump(self.root / "dump")
        self.sequence = 0

    def run_import(self, **options):
        self.fixture.write()
        self.sequence += 1
        path = self.root / f"report-{self.sequence}.json"
        call_command("import_legacy", stage="correspondence", dump_dir=self.fixture.root, report=path,
                     verbosity=0, stdout=StringIO(), **options)
        return json.loads(path.read_text(encoding="utf-8"))

    def test_source_collisions_and_reply_dates(self):
        report = self.run_import()
        self.assertEqual(IncomingLetter.objects.count(), 6)
        self.assertEqual(report["tables"]["ВходПисьмаЖС"]["merged"], 1)
        self.assertEqual(IncomingLetter.objects.get(reg_no="A", reg_date=date(2020, 1, 1)).resolution, "К исполнению")
        self.assertEqual(OutgoingLetter.objects.get(number="1").reply_to.reg_date, date(2021, 1, 1))
        self.assertIsNone(OutgoingLetter.objects.get(number="2").reply_to)
        self.assertIsNone(OutgoingLetter.objects.get(number="3").reply_to)
        self.assertEqual(OutgoingLetter.objects.get(number="4").reply_to.reg_no, "C")
        self.assertIsNone(OutgoingLetter.objects.get(number="5").reply_to)
        self.assertEqual(OutgoingLetter.objects.get(number="8").reply_to.legacy_source, "js")
        self.assertIn("letter_reply_ambiguous", report["event_summary"])

    def test_outgoing_merge_keeps_reply_fields_together(self):
        self.run_import()
        self.assertEqual(OutgoingLetter.objects.count(), 8)
        self.assertEqual(OutgoingLetter.objects.get(number="1").subject, "Дополнение")
        self.assertEqual(OutgoingLetter.objects.get(number="6").reply_to.reg_date, date(2019, 1, 1))
        seventh = OutgoingLetter.objects.get(number="7")
        self.assertEqual(seventh.reply_reference, "A")
        self.assertIsNone(seventh.reply_to)
        self.assertIsNone(OutgoingLetter.objects.get(number="1").object)

    def test_nul_source_round_trip_and_strict_reader(self):
        report = self.run_import()
        dump = Dump(self.fixture.root)
        allowed = dump.rows("Письма", nul_columns=("Текст",))
        self.assertEqual(allowed[0]["Текст"], "Начало\0\r\nконец")
        with self.assertRaisesMessage(LegacyError, "NUL"):
            dump.rows("Письма")
        letter = OutgoingLetter.objects.get(number="1")
        self.assertEqual(letter.text, "Начало\r\nконец")
        source = LegacyRecord.objects.get(table="Письма", key=letter.legacy_key)
        self.assertEqual("\0".join(source.source_data["Текст"]["nul_separated_parts"]), "Начало\0\r\nконец")
        self.assertEqual(letter.legacy_extra, source.source_data)
        self.assertEqual(report["event_summary"]["letter_embedded_nul"], 1)

    def test_existing_surname_and_phone_resolve_to_same_executor(self):
        self.fixture.rows["Акты"][0]["Провер2"] = "Сидоров Сергей Сергеевич"
        self.fixture.rows["ВходПисьма"][0]["Исполнит"] = "Сидоров"
        self.fixture.rows["Письма"][0]["Исполнит"] = "Сидоров С.С. 40-54-61"
        self.run_import()
        incoming = IncomingLetter.objects.get(reg_no="A", reg_date=date(2020, 1, 1))
        self.assertEqual(incoming.executor.full_name, "Сидоров Сергей Сергеевич")
        self.assertEqual(OutgoingLetter.objects.get(number="1").executor, incoming.executor)

    def test_templates_dry_run_and_repeat_preserve_user_edits(self):
        self.assertEqual(self.run_import(dry_run=True)["status"], "rolled_back")
        self.assertFalse(IncomingLetter.objects.exists())
        self.assertFalse(LegacyRecord.objects.exists())
        first = self.run_import()
        self.assertEqual(LetterTemplate.objects.get().text, "  Текст\r\n")
        self.assertEqual(TextTemplate.objects.filter(code="1").count(), 2)
        OutgoingLetter.objects.filter(number="1").update(text="Редакция в новой системе")
        repeat = self.run_import()
        self.assertEqual(first["model_counts"], repeat["model_counts"])
        self.assertEqual(OutgoingLetter.objects.get(number="1").text, "Редакция в новой системе")
        self.assertEqual(repeat["tables"]["ПисьмаЖС"]["reused"], 4)
        self.fixture.rows["Письма"][0]["Текст"] = "Начало\r\nконец"
        with self.assertRaisesMessage(CommandError, "исходная строка изменилась"):
            self.run_import()
