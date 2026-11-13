"""Третья очередь: административные дела, отказы и журналы."""
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.contrib.contenttypes.models import ContentType

from core.models import LegacyRecord
from inspections.models import AdminCase, Notice, PreventiveMeasure, Refusal, Suspension
from .importer import filled, string_fields
from .inspections import InspectionImporter, person_key
from .reader import LegacyError, district_key, json_key, normalized, text


class RegistryImporter(InspectionImporter):
    TABLE_KEYS = {
        "Основная": ("Код", "Исполнит"),
        "ОсновнаяЖС": ("Код", "Исполнит"),
        "Отказы": ("КодРкшения",),
        "ОтказыЖС": ("КодРкшения",),
        "ЖурналПриостановок": ("НомПП",),
        "ЖурналПриостановокЖС": ("НомПП",),
        "ЖурналРегИзвещ": ("Код", "Район"),
        "ПМ": ("КодПМ",),
    }
    MODELS = (AdminCase, Refusal, Suspension, Notice, PreventiveMeasure)

    def run(self):
        rows = {table: self.read_register(table, columns, optional_tail=table.startswith("Основная"))
                for table, columns in self.TABLE_KEYS.items()}
        report = super().run()
        self.load_register_targets(rows, self.MODELS)

        self.progress("Административные дела, отказы и журналы")
        self.import_register(rows, "Основная", AdminCase, self.admin_case, paired=True)
        self.import_register(rows, "Отказы", Refusal, self.refusal, paired=True)
        self.import_register(rows, "ЖурналПриостановок", Suspension, self.suspension, paired=True)
        self.import_register(rows, "ЖурналРегИзвещ", Notice, self.notice)
        self.import_register(rows, "ПМ", PreventiveMeasure, self.preventive_measure)

        report["stage"] = "registries"
        report["tables"].update({table: {"read": len(source_rows), **self.counts[table]}
                                 for table, source_rows in rows.items()})
        report["model_counts"].update({model._meta.label: model.objects.count()
                                       for model in (*self.MODELS, LegacyRecord)})
        report["event_summary"] = dict(Counter(event["reason"] for event in self.events))
        return report

    def read_register(self, table, columns, *, optional_tail=False, nul_columns=()):
        self.dump.rows(table, nul_columns=nul_columns)
        missing = set(columns) - set(self.dump.tables[table][1])
        if missing:
            raise LegacyError(f"{table}: отсутствуют столбцы ключа: {', '.join(sorted(missing))}")

        def key(row):
            parts = [text(row[column]) for column in columns]
            required = parts[:-1] if optional_tail else parts
            if not all(required):
                raise LegacyError(f"{table}: пустой обязательный компонент ключа")
            return json_key(*parts)

        return dict(self.dump.keyed(table, key, nul_columns=nul_columns))

    def load_register_targets(self, tables, models):
        records = list(LegacyRecord.objects.filter(table__in=tables))
        self.records.update({(record.table, record.key): record for record in records})
        for model in models:
            ct = ContentType.objects.get_for_model(model)
            self.content_types[model] = ct
            self.targets[model] = model.objects.in_bulk(
                {record.object_id for record in records if record.content_type_id == ct.pk})

    def merge_register_values(self, table, main, archive):
        return filled(main, archive)

    def import_register(self, rows, table, model, convert, *, paired=False):
        archive = table + "ЖС"
        main_rows = rows[table]
        archive_rows = rows[archive] if paired else {}
        main_targets = {}
        merged_keys = set()
        self.progress(table)
        for index, (key, row) in enumerate(main_rows.items(), 1):
            if index % 1000 == 0:
                self.progress(f"{table}: {index}/{len(main_rows)}")
            target = self.existing(table, key, row, model)
            extra = archive_rows.get(key)
            merge = extra is not None and self.same_entry(table, row, extra)
            if merge:
                merged_keys.add(key)
            if target is None:
                effective = self.merge_register_values(table, row, extra) if merge else row
                origins = {column: "js" for column, value in effective.items()
                           if merge and text(value) and not text(row.get(column))}
                values = convert(effective, "main", origins)
                target = self.save(model(), {**values, **self.legacy("main", key, row)})
                self.link(table, key, row, target)
            elif merge and (archive, key) not in self.records:
                self.context = (archive, key)
                self.event("supplement_for_existing_record", needs_review=False)
            main_targets[key] = target

        for key, row in archive_rows.items():
            target = self.existing(archive, key, row, model)
            if target is not None:
                if key in merged_keys and target.pk != main_targets[key].pk:
                    raise LegacyError(f"{archive} {key}: слияние уже перенесённых записей требует сверки")
                continue
            if key in merged_keys:
                self.report_register_merge(table, main_rows[key], row)
                self.link(archive, key, row, main_targets[key], merged=True)
                continue
            if key in main_rows:
                self.event("registry_key_conflict", value=key)
            values = convert(row, "js", {})
            target = self.save(model(), {**values, **self.legacy("js", key, row)})
            self.link(archive, key, row, target)

    def report_register_merge(self, table, main, archive):
        if table != "Основная":
            return
        act_main, _ = self.resolve_inspection("main", main.get("КодПров"))
        act_archive, _ = self.resolve_inspection("js", archive.get("КодПров"))
        if text(main.get("КодПров")) and text(archive.get("КодПров")) and (
                text(main["КодПров"]) != text(archive["КодПров"]) or act_main != act_archive):
            self.event("case_inspection_conflict", "КодПров", archive.get("КодПров"))

    def same_entry(self, table, main, archive):
        if table == "Основная":
            # Согласованное правило для (Код, Исполнит).
            return True
        if table == "Отказы":
            columns = ("КодПров", "КодОбъекта", "Район", "НомРешен", "ДатаРеш")
            main_act, _ = self.resolve_inspection("main", main.get("КодПров"))
            archive_act, _ = self.resolve_inspection("js", archive.get("КодПров"))
            if main_act and archive_act and main_act != archive_act:
                return False
            code_column = "КодОбъекта"
            date_columns = ("ДатаРеш",)
        else:
            columns = ("Код", "Район", "ДатаИзвОПриост", "ДатаПриостСтр", "ДатаИзвОНачРаб", "ДатаНачРаб")
            code_column = "Код"
            date_columns = ("ДатаИзвОПриост", "ДатаПриостСтр")
        main_obj = self.object_by_key(main, "main", code_column)
        archive_obj = self.object_by_key(archive, "js", code_column)
        if main_obj and archive_obj and main_obj != archive_obj:
            return False
        for column in columns:
            a, b = text(main.get(column)), text(archive.get(column))
            if a and b and (district_key(a) != district_key(b) if column == "Район" else a != b):
                return False
        # Совпадающий номер строки сам по себе не устанавливает тождество события.
        if any(text(main.get(column)) and text(main[column]) == text(archive.get(column))
               for column in date_columns):
            return True
        shared = (main.keys() & archive.keys()) - {"rowguid"}
        return all(text(main[column]) == text(archive[column]) for column in shared)

    def object_by_key(self, row, source, column="Код"):
        district = self.district(row.get("Район"))
        if district is None and text(row.get("Район")):
            district = self.district(f"{text(row['Район'])} район")
        if district is None:
            return None
        try:
            code = int(text(row.get(column)))
        except ValueError:
            return None
        obj = self.objects.get((source, code, district.pk))
        return obj or self.objects.get(("js" if source == "main" else "main", code, district.pk))

    def linked_object(self, row, source, origins):
        obj = self.object_by_key(row, origins.get("Код", source))
        if obj is None:
            self.event("registry_object_unresolved", "Код / Район",
                       {"Код": row.get("Код"), "Район": row.get("Район")})
        return obj

    def linked_inspection(self, row, source, origins):
        code = row.get("КодПров")
        inspection, resolution = self.resolve_inspection(origins.get("КодПров", source), code)
        if inspection is None:
            self.event("registry_" + resolution, "КодПров", code)
        return inspection

    def linked_inspector(self, row, column):
        raw = text(row.get(column))
        if not raw:
            return None
        mapped = self.inspector_map.get(raw, raw)
        if mapped is None:
            return None
        ids = self.name_aliases.get(person_key(mapped), set())
        if len(ids) == 1:
            return self.inspectors[next(iter(ids))]
        self.event("registry_inspector_unresolved", column, raw)
        return None

    def dates(self, row, columns):
        return {field: self.date(row.get(column), column) for field, column in columns.items()}

    def amount(self, row, column):
        raw = text(row.get(column))
        if not raw:
            return None
        try:
            value = Decimal(raw.replace(",", "."))
            rounded = value.quantize(Decimal("0.01"))
            if value.is_finite() and value == rounded and abs(value) < Decimal("1e14"):
                return rounded
        except InvalidOperation:
            pass
        self.event("registry_invalid_amount", column, raw)
        return None

    def invitation_time(self, row):
        raw = text(row.get("ВремяПригл"))
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw).time()
        except ValueError:
            self.event("registry_invalid_invitation_time", "ВремяПригл", raw)
            return None

    def admin_case(self, row, source, origins):
        values = string_fields(row, {
            "person_type": "ВидЛица", "official": "ДолжЛицо", "legal_entity": "ЮрЛицо",
            "facts": "ФактСобыт", "article_koap": "СтатьяКРФ", "protocol_no": "НомПротокола",
            "resolution_no": "НомПост", "prescription_no": "НомПредписан", "punishment_raw": "ВидНаказ",
        })
        if not values["facts"]:
            values["facts"] = text(row.get("Нарушение"))
        punishment = normalized(values["punishment_raw"])
        if punishment == "штраф" or (punishment.startswith("админ") and punishment.endswith(" штраф")):
            values["punishment"] = AdminCase.Punishment.FINE
        elif punishment == "предупреждение":
            values["punishment"] = AdminCase.Punishment.WARNING
        else:
            values["punishment"] = AdminCase.Punishment.OTHER if punishment else ""
        values.update(self.dates(row, {
            "protocol_date": "ДатПроток", "resolution_date": "ДатПост", "prescription_date": "ДатПредпис",
            "prescription_deadline": "СрокПредпис", "paid_date": "Оплата", "decision_date": "ДатаВынесРеш",
            "extension_decision_date": "ДатаРешен", "extended_until": "СрокПродлен", "invitation_date": "ДатаПриглаш",
        }))
        return {**values, "inspection": self.linked_inspection(row, source, origins),
                "inspector": self.linked_inspector(row, "Исполнит"),
                "fine": self.amount(row, "Штраф"), "paid_amount": self.amount(row, "ОплатаШтрафа"),
                "invitation_time": self.invitation_time(row)}

    def refusal(self, row, source, origins):
        act = self.linked_inspection(row, source, origins)
        explicit = self.object_by_key(row, origins.get("КодОбъекта", source), "КодОбъекта")
        object_id = act.object_id if act else None
        if object_id and explicit and object_id != explicit.pk:
            self.event("refusal_object_conflict", "КодОбъекта", row.get("КодОбъекта"))
        if not object_id and not explicit:
            self.event("registry_object_unresolved", "КодОбъекта / Район",
                       {"КодОбъекта": row.get("КодОбъекта"), "Район": row.get("Район")})
        return {**string_fields(row, {"number": "НомРешен", "approved_by": "РешенУтверждено",
                                      "requested_conclusion": "ЗаявленЗаключ"}),
                "date": self.date(row.get("ДатаРеш"), "ДатаРеш"), "inspection": act,
                "object_id": object_id or (explicit.pk if explicit else None)}

    def suspension(self, row, source, origins):
        return {**self.dates(row, {
            "notice_date": "ДатаИзвОПриост", "suspended_date": "ДатаПриостСтр",
            "resume_notice_date": "ДатаИзвОНачРаб", "resumed_date": "ДатаНачРаб",
            "conservation_order_date": "ДатаПриказаОКонсерв",
        }), "object": self.linked_object(row, source, origins)}

    def notice(self, row, source, origins):
        return {**string_fields(row, {"number": "НомИзвСрок", "reg_number": "НомРегСрок", "note": "Примеч"}),
                **self.dates(row, {"date": "ДатаИзвСрок", "reg_date": "ДатаРегСрок"}),
                "object": self.linked_object(row, source, origins), "inspector": self.linked_inspector(row, "Провер")}

    def preventive_measure(self, row, source, origins):
        return {**string_fields(row, {
            "kind": "ВидПМ", "act_no": "НомАктаПМ", "decision": "РешениеПМ", "form": "ФомаПМ",
            "place": "МестоПровед", "act_place": "МестоСоставл", "info": "Информация",
            "consultation": "Консультация", "result": "Результат", "result_text": "РезультатТекст",
            "refusal": "ОтказОтПМ", "erknm_no": "НомЕРКНМ", "qr_code": "QrКод",
        }), **self.dates(row, {"act_date": "ДатаАктаПМ", "conducted_date": "ДатаПровПМ", "erknm_date": "ДатаЕркнм"}),
                "object": self.linked_object(row, source, origins),
                "organization": self.organization(source, row.get("КодОрганиз"), "КодОрганиз"),
                "inspector": self.linked_inspector(row, "Инспектор")}
