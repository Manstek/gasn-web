"""Четвёртая очередь переноса: переписка и текстовые шаблоны."""
from collections import Counter, defaultdict
from datetime import datetime
import re

from core.models import LegacyRecord
from correspondence.models import IncomingLetter, LetterTemplate, OutgoingLetter, TextTemplate
from .importer import string_fields
from .inspections import person_key
from .reader import text
from .registries import RegistryImporter


MAIL_KEYS = {
    "ВходПисьма": ("КодВходПисьма",),
    "ВходПисьмаЖС": ("КодВходПисьма",),
    "Письма": ("ИсходПисьмо", "Дата"),
    "ПисьмаЖС": ("ИсходПисьмо", "Дата"),
    "ТекстПисьма": ("КодТекста",),
    "ПредметПроверки1": ("Код",),
    "ПереченьДокументов": ("Код",),
}
MAIL_MODELS = (IncomingLetter, OutgoingLetter, LetterTemplate, TextTemplate)
OUTGOING_TABLES = {"Письма", "ПисьмаЖС"}
REPLY_COLUMNS = ("ВходПисьм", "ДатаВходПисьмаРег")


def source_date(value):
    try:
        result = datetime.fromisoformat(text(value)).date()
    except ValueError:
        return None
    return result if 1980 <= result.year <= 2040 else None


class CorrespondenceImporter(RegistryImporter):
    def run(self):
        rows = {table: self.read_register(table, columns, nul_columns=("Текст",) if table in OUTGOING_TABLES else ())
                for table, columns in MAIL_KEYS.items()}
        report = super().run()
        self.load_register_targets(rows, MAIL_MODELS)
        self.flag_embedded_nul(rows)
        for inspector in self.inspectors.values():
            if inspector.short_name:
                self.name_aliases[person_key(inspector.short_name)].add(inspector.pk)

        self.progress("Переписка и текстовые шаблоны")
        self.import_register(rows, "ВходПисьма", IncomingLetter, self.incoming, paired=True)
        self.index_incoming(rows)
        self.import_register(rows, "Письма", OutgoingLetter, self.outgoing, paired=True)
        self.import_register(rows, "ТекстПисьма", LetterTemplate, self.letter_template)
        self.import_register(rows, "ПредметПроверки1", TextTemplate, self.inspection_subject)
        self.import_register(rows, "ПереченьДокументов", TextTemplate, self.document_list)

        report["stage"] = "correspondence"
        report["tables"].update({table: {"read": len(source_rows), **self.counts[table]}
                                 for table, source_rows in rows.items()})
        report["model_counts"].update({model._meta.label: model.objects.count()
                                       for model in (*MAIL_MODELS, LegacyRecord)})
        report["event_summary"] = dict(Counter(event["reason"] for event in self.events))
        return report

    def flag_embedded_nul(self, rows):
        for table in OUTGOING_TABLES:
            for key, row in rows[table].items():
                count = (row.get("Текст") or "").count("\0")
                if count and (table, key) not in self.records:
                    self.context = (table, key)
                    self.event("letter_embedded_nul", "Текст", count)

    def stored_source(self, row):
        value = row.get("Текст") or ""
        if "\0" in value:
            # JSONB не допускает NUL. Соединение частей через NUL восстанавливает оригинал.
            return {**row, "Текст": {"nul_separated_parts": value.split("\0")}}
        return super().stored_source(row)

    def same_entry(self, table, main, archive):
        if table == "Письма":
            return True  # Согласованный составной ключ: исходящий номер и дата.
        if table == "ВходПисьма":
            main_guid, archive_guid = (text(row.get("rowguid")).casefold() for row in (main, archive))
            if main_guid and archive_guid:
                return main_guid == archive_guid
            columns = ("ВходПисьм", "ДатаВходПисьмаРег", "НомПисьма", "ДатаПисьма", "Корреспонд", "Содерж")
            return (all(text(main.get(column)) for column in columns[:2])
                    and all(text(main.get(column)) == text(archive.get(column)) for column in columns))
        return super().same_entry(table, main, archive)

    def merge_register_values(self, table, main, archive):
        values = super().merge_register_values(table, main, archive)
        if table == "Письма" and any(text(main.get(column)) for column in REPLY_COLUMNS):
            # Номер и дата ссылки должны происходить из одной исходной строки.
            values.update({column: main.get(column) for column in REPLY_COLUMNS})
        return values

    def report_register_merge(self, table, main, archive):
        super().report_register_merge(table, main, archive)
        if table != "Письма" or not all(text(row.get("ВходПисьм")) for row in (main, archive)):
            return
        main_id, _ = self.resolve_reply(main, "main")
        archive_id, _ = self.resolve_reply(archive, "js")
        main_number, archive_number = (text(row["ВходПисьм"]).casefold() for row in (main, archive))
        main_date, archive_date = (source_date(row.get("ДатаВходПисьмаРег")) for row in (main, archive))
        if main_number != archive_number or (main_date and archive_date and main_date != archive_date) or (
                main_id and archive_id and main_id != archive_id):
            self.event("letter_reply_conflict", "ВходПисьм / ДатаВходПисьмаРег",
                       {column: archive.get(column) for column in REPLY_COLUMNS})

    def index_incoming(self, rows):
        self.incoming_index = defaultdict(list)
        for source, table in (("main", "ВходПисьма"), ("js", "ВходПисьмаЖС")):
            for key, row in rows[table].items():
                number = text(row.get("ВходПисьм")).casefold()
                if number:
                    target_id = self.records[table, key].object_id
                    self.incoming_index[source, number].append((source_date(row.get("ДатаВходПисьмаРег")), target_id))

    def resolve_reply(self, row, source):
        number = text(row.get("ВходПисьм")).casefold()
        raw_date = text(row.get("ДатаВходПисьмаРег"))
        if not number:
            return None, "letter_reply_without_number" if raw_date else None
        reg_date = source_date(raw_date)
        if raw_date and reg_date is None:
            return None, "letter_reply_invalid_date"
        sent = source_date(row.get("Дата"))
        for candidate_source in (source, "js" if source == "main" else "main"):
            matches = [(date, pk) for date, pk in self.incoming_index.get((candidate_source, number), ())
                       if not raw_date or date == reg_date]
            if not matches:
                continue
            candidates = {pk for date, pk in matches if sent is None or date is None or date <= sent}
            if len(candidates) == 1:
                return next(iter(candidates)), None
            return None, "letter_reply_ambiguous" if candidates else "letter_reply_after_outgoing"
        return None, "letter_reply_unresolved"

    def department(self, row):
        raw = row.get("КодОтдела")
        code = self.integer(raw, "КодОтдела")
        department = self.departments.get(code)
        if code is not None and department is None:
            self.event("letter_department_unresolved", "КодОтдела", raw)
        return department

    def letter_executor(self, row):
        raw = text(row.get("Исполнит"))
        if not raw:
            return None
        mapped = self.inspector_map.get(raw, raw)
        if mapped is None:
            return None
        candidates = self.name_aliases.get(person_key(mapped), set())
        if not candidates:
            # В старых письмах после фамилии или инициалов бывает служебный телефон.
            name = re.sub(r"\s+\+?\d[\d\s()\-]+$", "", mapped)
            name = re.sub(r"([а-яё])([А-ЯЁ]\.)", r"\1 \2", name)
            candidates = self.name_aliases.get(person_key(name), set())
        if len(candidates) == 1:
            return self.inspectors[next(iter(candidates))]
        self.event("letter_executor_unresolved", "Исполнит", raw)
        return None

    def incoming(self, row, source, origins):
        return {**string_fields(row, {
                    "reg_no": "ВходПисьм", "letter_no": "НомПисьма", "correspondent": "Корреспонд",
                    "summary": "Содерж", "resolution": "Резолюц", "completion_mark": "ОтмИсполнен",
                    "notes": "ОсобОтметки", "district_raw": "Район",
                }), **self.dates(row, {"reg_date": "ДатаВходПисьмаРег", "letter_date": "ДатаПисьма", "deadline": "СрокИсполн"}),
                "district": self.district(row.get("Район")), "department": self.department(row),
                "executor": self.letter_executor(row)}

    def outgoing(self, row, source, origins):
        reply_id, reason = self.resolve_reply(row, origins.get("ВходПисьм", source))
        if reason:
            self.event(reason, "ВходПисьм / ДатаВходПисьмаРег", {column: row.get(column) for column in REPLY_COLUMNS})
        return {**string_fields(row, {
                    "number": "ИсходПисьмо", "subject": "Очем", "addressee": "КомуФИО",
                    "addressee_position": "ДолжнКому", "second_addressee": "КомуФИО2",
                    "second_addressee_position": "ДолжнКому2", "greeting": "Уважаем",
                    "signed_by": "ПодписьПисьма", "reply_reference": "ВходПисьм", "reply_note": "ОтветНа",
                    "district_raw": "Район", "locality": "ГородСело", "street_type": "Вид",
                    "street": "Наименован", "house": "Дом", "apartment": "Кв", "postal_code": "ПочтИндекс",
                }), "date": self.date(row.get("Дата"), "Дата"),
                "text": (row.get("Текст") or "").replace("\0", ""), "attachments": row.get("Приложен") or "",
                "district": self.district(row.get("Район")), "department": self.department(row),
                "executor": self.letter_executor(row), "reply_to_id": reply_id}

    def letter_template(self, row, source, origins):
        return {"code": text(row["КодТекста"]), "text": row.get("Текст") or "",
                "greeting": row.get("Уважаем") or "", "attachments": row.get("Приложен") or ""}

    def inspection_subject(self, row, source, origins):
        return {"kind": TextTemplate.Kind.INSPECTION_SUBJECT, "code": text(row["Код"]),
                "text": row.get("ПредметПроверки1") or ""}

    def document_list(self, row, source, origins):
        return {"kind": TextTemplate.Kind.DOCUMENT_LIST, "code": text(row["Код"]),
                "text": row.get("ПредметПроверки1") or ""}
