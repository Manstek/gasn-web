"""Первая очередь переноса: справочники, инспекторы, организации и объекты."""
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
import math
import re

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from core.models import (ConstructionKind, ConstructionObject, Department, District, Expertise,
                         Inspector, LegacyRecord, Organization, OrganizationRepresentative, Permit)
from inspections.models import MandatoryRequirement, NormativeDocument, ViolationTemplate, ViolationType
from .reader import LegacyError, district_key, fingerprint, json_key, normalized, text


INSPECTOR_FIELDS = {
    "full_name": "Исполнит", "short_name": "ИсполнитКоротк", "position": "Должность",
    "name_dative": "ИсполнитДП", "name_genitive": "ИсполнитРП", "name_prepositional": "ИсполнитПП",
    "name_with_initials": "ИсполнитСИнициал", "name_possessive": "ИсполнитЧьи",
    "position_dative": "ДолжностьДП", "position_genitive": "ДолжностьРП",
    "position_prepositional": "ДолжностьПП", "phone": "ТелефонИсполнит",
    "position_full": "ДолжностьПолностью", "position_in_act": "ДолжностьАкт",
}
ORGANIZATION_FIELDS = {
    "short_name": "ИмяЛицензианта", "full_name": "ПолноеНаименов", "full_name_dative": "ПолноеНаименовДП",
    "name_genitive": "НаимнованиеРП", "inn": "ИНН", "ogrn": "ОГРН", "registration_number": "НомРегистрЮрЛица",
    "legal_address": "АдресРегистрац", "postal_code": "ПочтовыйИндекс", "postal_address": "ПочтовыйАдрес",
    "other_addresses": "ПрочиеАдреса", "email": "ЭлПочта", "head_last_name": "Руководитель",
    "head_first_name": "ИмяРуководителя", "head_middle_name": "ОтчествоРуководителя",
    "head_position": "ДолжРуковод", "head_position_dative": "ДолжРуководДП", "head_name_dative": "РуководитДатПод",
    "head_phone": "ТелефонРуководителя", "fax": "Факс", "greeting": "Уважаем", "bank_details": "БанковскиеРеквизиты",
    "license_number": "НомерЛицензии", "certificate_issued_by": "СвидетельствоВыдано", "sro_name": "НаименСРО",
    "sro_email": "ЭлАдресСРО", "msp_status": "СубъектМСП", "activity_raw": "ВидДеят",
}
OBJECT_FIELDS = {
    "name": "НаимОбъекта", "address": "АдресОбъекта", "residential_area": "ЖилойРайон", "okrug": "Округ",
    "cadastral_number": "КадастровыйНомер", "work_type_raw": "ВидРабот", "financing": "Финансир",
    "ownership": "ВидСобственности", "other_contractors": "ПрочиеПодрядчики", "unit": "ЕдИзм",
    "floors": "Этажность", "material": "Материал", "case_number": "НомерДела", "archive_note": "СданоВАрхив",
    "conclusion_number": "НомЗакл", "program_change_reason": "ОснованиеИзмПрограммы", "state": "Состоян",
    "special_marks": "ОсобыеОтметки", "notes": "Примечание", "other_characteristics": "ПрочХарактер",
    "assignment_number": "НомПриказа", "start_notice_number": "НомИзвещНачало",
    "notification_number": "РегНомУведомл", "project_code": "РегНомПроектДок", "project_author": "ПроектРазработан",
    "program_approver": "ПрограммаУтверждена", "program_endorser": "ПрограммаЗавизирована",
}
OBJECT_DATES = {
    "start_date": "НачСтр", "planned_date": "ОжидСсрокВвода", "pos_date": "СрокВводаПОС",
    "actual_date": "РеальныйСрокВвода", "case_started": "НачатоДело", "case_closed": "ОкончДело",
    "conclusion_date": "ДатаЗакл", "program_date": "ДатаПрограм", "program_corrected_date": "ДатаКорректПрограм",
    "assignment_date": "ДатаПриказа", "start_notice_date": "ДатаИзвещНачало", "notification_date": "ДатаУведомлен",
}
OBJECT_NUMBERS = {"quantity": "Колич", "land_area": "ПлощадЗемУчастка", "built_area": "ПлощадьЗастройки",
                  "length": "Протяженность", "actual_area": "РеальнаяПлощВвода"}
OBJECT_BOOLEANS = {"is_not_supervised": "НеПоднадзорнОбъект", "is_hazardous": "ОпаснПроизвОбъект",
                   "is_sez": "ОбъектОЭЗ", "is_written_off": "ОтметкаОСписании"}
ORG_LINKS = {"developer": "КодЗастр", "customer": "КодЗак", "contractor": "КодПод",
             "contractor2": "КодПод2", "contractor3": "КодПод3", "designer": "КодПроектир"}
WORK_TYPES = {"строительство": "construction", "реконструкция": "reconstruction", "капитальный ремонт": "overhaul"}
RISK_CATEGORIES = {"высокий риск": "high", "значительный риск": "significant", "умеренный риск": "moderate"}
KIND_ALIASES = {"коммунальное": "коммунальное строительство", "объекты торговли": "объекты торговли и питания"}


def string_fields(row, mapping):
    return {field: text(row.get(column)) for field, column in mapping.items()}


def filled(main, extra):
    """Приоритет основной строки; только пустые значения дополняются из ЖС."""
    return {column: main.get(column) if text(main.get(column)) else extra.get(column)
            for column in main.keys() | extra.keys()}


class Importer:
    TABLES = ("Районы", "Классификатор", "ВидыНарушений", "РеестрОТ", "НормативнДокументы", "Нарушения",
              "Исполнители", "Исполнители1", "Организации", "ОрганизацииЖС", "Объекты", "ОбъектыЖС")

    def __init__(self, dump, inspector_map=None, progress=None):
        self.dump = dump
        self.inspector_map = inspector_map or {}
        self.progress = progress or (lambda message: None)
        self.counts = defaultdict(Counter)
        self.events = []
        self.context = ("", "")
        self.aliases = defaultdict(set)
        self.inspectors = {}
        self.organizations = {}
        self.objects = {}
        self.main_organizations = {}
        self.main_objects = {}
        self.records = {}
        self.content_types = {}
        self.review_keys = set()
        self.targets = {}

    def event(self, reason, field=None, value=None, *, needs_review=True):
        table, key = self.context
        self.events.append({"table": table, "key": key, "reason": reason, "field": field, "value": value})
        if needs_review:
            self.review_keys.add(self.context)

    def source_rows(self, table, key):
        for number, item in enumerate(self.dump.keyed(table, key), 1):
            if number % 1000 == 0:
                self.progress(f"{table}: {number}/{len(self.dump.rows(table))}")
            yield item

    def integer(self, value, field, required=False):
        if not text(value):
            if required:
                raise LegacyError(f"{self.context}: пустой обязательный ключ {field}")
            return None
        try:
            return int(text(value))
        except ValueError:
            if required:
                raise LegacyError(f"{self.context}: некорректный ключ {field}: {value}") from None
            self.event("invalid_integer", field, value)
            return None

    def number(self, value, field):
        if not text(value):
            return None
        try:
            result = float(text(value).replace(",", "."))
            if math.isfinite(result):
                return result
        except ValueError:
            pass
        self.event("invalid_number", field, value)
        return None

    def date(self, value, field):
        if not text(value):
            return None
        try:
            result = datetime.fromisoformat(text(value)).date()
            if 1980 <= result.year <= 2040:
                return result
        except ValueError:
            pass
        self.event("invalid_date", field, value)
        return None

    def boolean(self, value, field):
        if not text(value):
            return False
        if value in ("0", "1"):
            return value == "1"
        self.event("invalid_boolean", field, value)
        return False

    def save(self, obj, values):
        for field, value in values.items():
            setattr(obj, field, value)
        # Не обрезаем длинный текст и не надеемся на нестрогую SQLite в тестах.
        for field in obj._meta.concrete_fields:
            if field.primary_key or field.is_relation or field.auto_created:
                continue
            value = getattr(obj, field.attname)
            if value is None:
                if not field.null:
                    raise LegacyError(f"{self.context}: обязательное поле {field.name} пусто")
                continue
            try:
                field.run_validators(value)
            except ValidationError as exc:
                raise LegacyError(f"{self.context}: {obj._meta.label}.{field.name}: {exc.messages}") from exc
        obj.save()
        return obj

    def existing(self, table, key, row, model):
        self.context = (table, key)
        record = self.records.get((table, key))
        if record is None:
            return None
        if record.fingerprint != fingerprint(row):
            raise LegacyError(f"{table} {key}: исходная строка изменилась после импорта. "
                              "Нужна отдельная сверка снимков; данные не перезаписаны.")
        if record.content_type_id != self.content_types[model].pk:
            raise LegacyError(f"{table} {key}: неверный тип результата в соответствии")
        obj = self.targets[model].get(record.object_id)
        if obj is None:
            raise LegacyError(f"{table} {key}: ранее импортированная запись удалена")
        self.counts[table]["reused"] += 1
        return obj

    def link(self, table, key, row, obj, merged=False, needs_review=False):
        record = LegacyRecord.objects.create(
            table=table, key=key, content_type=self.content_types[type(obj)], object_id=obj.pk,
            fingerprint=fingerprint(row), source_data=self.stored_source(row),
            needs_review=needs_review or (table, key) in self.review_keys)
        self.records[table, key] = record
        self.counts[table]["merged" if merged else "created"] += 1
        return obj

    def stored_source(self, row):
        return row

    def legacy(self, source, key, row):
        return {"legacy_source": source, "legacy_key": key, "legacy_extra": self.stored_source(row)}

    def fill_object(self, obj, values):
        # При новом объединении сохраняем существующие пользовательские правки.
        missing = {k: v for k, v in values.items() if getattr(obj, k) in (None, "") and v not in (None, "")}
        if missing:
            self.save(obj, missing)

    def run(self):
        # Вся структура проверяется до первой записи в БД.
        required = {
            "Районы": {"Район", "КодРайона"}, "Классификатор": {"КодСтроит", "ВидСтроительства"},
            "ВидыНарушений": {"КодВидаНар", "ВидНаруш"}, "РеестрОТ": {"Код", "НаимОТ"},
            "НормативнДокументы": {"НормДок"}, "Нарушения": {"КодНаруш", "Наруш"},
            "Исполнители": {"Исполнит", "ИсполнитКоротк"}, "Исполнители1": {"Исполнит", "ИсполнитКоротк"},
            "Организации": {"КодОрг", "ИмяЛицензианта"}, "ОрганизацииЖС": {"КодОрг", "ИмяЛицензианта"},
            "Объекты": {"Код", "Район", "НаимОбъекта"}, "ОбъектыЖС": {"Код", "Район", "НаимОбъекта"},
        }
        for table in self.TABLES:
            if table not in self.dump.tables:
                raise LegacyError(f"В дампе нет таблицы {table}")
            missing = required[table] - set(self.dump.tables[table][1])
            if missing:
                raise LegacyError(f"{table}: отсутствуют обязательные столбцы: {', '.join(sorted(missing))}")
            self.dump.rows(table)
        self.records = {(r.table, r.key): r for r in LegacyRecord.objects.filter(
            table__in=(*self.TABLES, "ИнспекторыВнеСправочника"))}
        models = (District, ConstructionKind, ViolationType, MandatoryRequirement, NormativeDocument,
                  ViolationTemplate, Inspector, Organization, ConstructionObject)
        self.content_types = {model: ContentType.objects.get_for_model(model) for model in models}
        self.targets = {model: model.objects.in_bulk(
            {r.object_id for r in self.records.values() if r.content_type_id == self.content_types[model].pk})
                        for model in models}
        self.references()
        self.import_inspectors()
        self.import_organizations()
        self.import_objects()
        return {"stage": "core", "tables": {t: {"read": len(self.dump.rows(t)), **self.counts[t]}
                                               for t in self.TABLES},
                "extra_inspectors": dict(self.counts["ИнспекторыВнеСправочника"]),
                "model_counts": {model._meta.label: model.objects.count() for model in (
                    *models, OrganizationRepresentative, Permit, Expertise, LegacyRecord)},
                "event_summary": dict(Counter(event["reason"] for event in self.events)),
                "events": self.events}

    def references(self):
        self.progress("Справочники")
        definitions = [
            ("Районы", District, "Район", {"name": "Район"}, "КодРайона"),
            ("Классификатор", ConstructionKind, "КодСтроит", {"name": "ВидСтроительства"}, "КодСтроит"),
            ("ВидыНарушений", ViolationType, "КодВидаНар", {"name": "ВидНаруш"}, "КодВидаНар"),
            ("РеестрОТ", MandatoryRequirement, "Код", {"code": "Код", "name": "НаимОТ", "law": "Закон"}, None),
            ("НормативнДокументы", NormativeDocument, "НормДок",
             {"code": "НормДок", "short_name": "НаимНормДок", "full_name": "ПолнНаименован", "notes": "Примечан"}, None),
            ("Нарушения", ViolationTemplate, "КодНаруш", {
                "text": "Наруш", "normative_doc_name": "НаимНормДок", "normative_doc_code": "НормДок",
                "section": "Раздел", "clause": "ПозицНормДок", "allowed_deviation": "ДопустОткл",
                "classification": "Классификац", "notes": "Примечан"}, "КодНаруш"),
        ]
        for table, model, key_column, mapping, code_column in definitions:
            for key, row in self.source_rows(table, lambda r: json_key(text(r.get(key_column)))):
                if self.existing(table, key, row, model):
                    continue
                values = string_fields(row, mapping)
                if not text(row.get(key_column)):
                    raise LegacyError(f"{table}: пустой ключ {key_column}")
                if code_column:
                    values["legacy_code"] = self.integer(row.get(code_column), code_column, required=True)
                lookup = {"legacy_code": values["legacy_code"]} if code_column and model != District else {
                    "code" if "code" in values else "name": values.get("code", values.get("name"))}
                # Не присваиваем импорт существующим записям без подтверждённого происхождения.
                if model.objects.filter(**lookup).exists():
                    raise LegacyError(f"{table} {key}: запись уже есть без соответствия импорта")
                self.link(table, key, row, self.save(model(), values))
        self.districts = {district_key(d.name): d for d in District.objects.all()}
        self.kinds = {normalized(k.name): k for k in ConstructionKind.objects.all()}
        self.departments = {d.code: d for d in Department.objects.all()}
        if not {1, 2, 3, 4}.issubset(self.departments):
            raise LegacyError("Ожидались отделы с кодами 1–4. Примените миграции и проверьте справочник.")

    def add_aliases(self, obj, row):
        for column in ("Исполнит", "ИсполнитКоротк", "ИсполнитСИнициал"):
            if text(row.get(column)):
                self.aliases[normalized(row[column])].add(obj.pk)
        parts = text(row.get("Исполнит")).split()
        if len(parts) == 3:
            self.aliases[normalized(f"{parts[0]} {parts[1][0]}.{parts[2][0]}.")].add(obj.pk)
        self.inspectors[obj.pk] = obj

    def import_inspectors(self):
        self.progress("Инспекторы")
        by_name = {}
        for table in ("Исполнители", "Исполнители1"):
            key_function = lambda r: json_key(text(r.get("rowguid"))) if text(r.get("rowguid")) else json_key(
                text(r.get("Исполнит")), text(r.get("ИсполнитКоротк")), text(r.get("Должность")))
            for key, row in self.source_rows(table, key_function):
                obj = self.existing(table, key, row, Inspector)
                name = normalized(row.get("Исполнит"))
                if not name:
                    raise LegacyError(f"{table} {key}: нет ФИО")
                if obj is None:
                    values = string_fields(row, INSPECTOR_FIELDS)
                    merged = name in by_name
                    obj = by_name.get(name)
                    if obj is not None:
                        self.fill_object(obj, values)
                    else:
                        obj = self.save(Inspector(), {**values, "is_active": table == "Исполнители",
                                                     **self.legacy("main", key, row)})
                    self.link(table, key, row, obj, merged=merged)
                by_name.setdefault(name, obj)
                self.add_aliases(obj, row)
        for record in self.records.values():
            if record.table == "ИнспекторыВнеСправочника":
                obj = self.targets[Inspector].get(record.object_id)
                if obj is None:
                    raise LegacyError(f"Удалён инспектор вне справочника: {record.key}")
                self.add_aliases(obj, {"Исполнит": obj.full_name,
                                      "ИсполнитКоротк": record.source_data["Инспектор"]})

    def inspector(self, value):
        if not text(value):
            return None
        raw = text(value)
        if raw in self.inspector_map:
            mapped = self.inspector_map[raw]
            if mapped is None:
                return None
            candidates = self.aliases.get(normalized(mapped), set())
            if len(candidates) != 1:
                raise LegacyError(f"Неоднозначное/неизвестное ФИО в inspector-map: {raw} → {mapped}")
            return self.inspectors[next(iter(candidates))]
        key = normalized(raw)
        candidates = self.aliases.get(key, set())
        # Телефон после фамилии и инициалы — не часть имени справочника.
        if not candidates:
            cleaned = re.sub(r"\s+\d[\d\s()\-+]*$", "", key)
            candidates = self.aliases.get(cleaned, set())
        if len(candidates) == 1:
            return self.inspectors[next(iter(candidates))]
        if len(candidates) > 1:
            self.event("ambiguous_inspector", "Инспектор", raw)
            return None
        # Неразобранные составные ФИО не превращаются в выдуманного сотрудника.
        if not re.fullmatch(r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?(?:\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.)?", raw):
            self.event("unresolved_inspector", "Инспектор", raw)
            return None
        surname = normalized(raw.split()[0])
        if self.aliases.get(surname):
            self.event("unresolved_inspector_initials", "Инспектор", raw)
            return None
        source = "js" if self.context[0].endswith("ЖС") else "main"
        obj = self.save(Inspector(), {"full_name": raw, "short_name": raw.split()[0], "is_active": False,
                                     **self.legacy(source, json_key("unlisted", raw), {"Инспектор": raw})})
        self.link("ИнспекторыВнеСправочника", json_key(raw), {"Инспектор": raw}, obj, needs_review=True)
        self.inspectors[obj.pk] = obj
        self.aliases[key].add(obj.pk)
        self.event("created_retired_inspector_needs_review", "Инспектор", raw)
        return obj

    def import_organizations(self):
        self.progress("Организации и представители")
        for source, table in (("main", "Организации"), ("js", "ОрганизацииЖС")):
            for key, row in self.source_rows(table, lambda r: json_key(text(r.get("КодОрг")))):
                code = text(row.get("КодОрг"))
                if not code:
                    raise LegacyError(f"{table}: пустой КодОрг")
                obj = self.existing(table, key, row, Organization)
                main = self.main_organizations.get(code) if source == "js" else None
                effective = filled(main[1], row) if main else row
                if obj is None:
                    values = string_fields(effective, ORGANIZATION_FIELDS)
                    raw_inn = values["inn"]
                    if raw_inn and not re.fullmatch(r"\d{10}|\d{12}", raw_inn):
                        numbers = re.findall(r"(?<!\d)(?:\d{12}|\d{10})(?!\d)", raw_inn)
                        values["inn"] = numbers[0] if len(numbers) == 1 else ""
                        self.event("normalized_inn" if values["inn"] else "invalid_or_ambiguous_inn", "ИНН", raw_inn)
                    if values["postal_code"] and not re.fullmatch(r"\d{6}", values["postal_code"]):
                        self.event("invalid_or_multiple_postal_codes", "ПочтовыйИндекс", values["postal_code"])
                        values["postal_code"] = ""
                    values["phones"] = "; ".join(text(effective.get(c)) for c in ("Тел_2", "Тел_3", "Тел_4")
                                                 if text(effective.get(c)))
                    values["license_issued_at"] = self.date(effective.get("ДатаВыдачи"), "ДатаВыдачи")
                    values["flag"] = self.boolean(effective.get("Отметка"), "Отметка")
                    if not values["short_name"]:
                        values["short_name"] = f"Организация №{code} (без названия)"
                        self.event("missing_name", "ИмяЛицензианта", code)
                    if main:
                        obj = main[0]
                        self.fill_object(obj, values)
                        if not text(main[1].get("Отметка")) and values["flag"] and not obj.flag:
                            self.save(obj, {"flag": True})
                    else:
                        obj = self.save(Organization(), {**values, **self.legacy(source, key, row)})
                    self.representatives(obj, effective)
                    self.link(table, key, row, obj, merged=bool(main))
                self.organizations[source, code] = obj
                if source == "main":
                    self.main_organizations[code] = (obj, row)

    def representatives(self, obj, row):
        for seq in range(1, 4):
            name, phone = text(row.get(f"Представит{seq}")), text(row.get(f"ТелПредстав{seq}"))
            if name or phone:
                values = {"full_name": name, "phone": phone}
                if obj.representatives.filter(**values).exists():
                    continue
                incomplete = obj.representatives.filter(full_name=name, phone="").first() if name else None
                if incomplete:
                    self.fill_object(incomplete, values)
                else:
                    self.save(OrganizationRepresentative(organization=obj), values)

    def organization(self, source, code, column):
        if not text(code):
            return None
        obj = self.organizations.get((source, text(code)))
        if obj is None:
            self.event("unresolved_organization", column, code)
        return obj

    def object_values(self, row, source, origins):
        values = string_fields(row, OBJECT_FIELDS)
        values.update({field: self.date(row.get(column), column) for field, column in OBJECT_DATES.items()})
        values.update({field: self.number(row.get(column), column) for field, column in OBJECT_NUMBERS.items()})
        values.update({field: self.boolean(row.get(column), column) for field, column in OBJECT_BOOLEANS.items()})
        if values["land_area"] is None and not text(row.get("ПлощадЗемУчастка")):
            values["land_area"] = self.number(row.get("ПлощЗемУчастка"), "ПлощЗемУчастка")
        values["work_type"] = WORK_TYPES.get(normalized(row.get("ВидРабот")), "other" if text(row.get("ВидРабот")) else "")
        values["risk_category"] = RISK_CATEGORIES.get(normalized(row.get("КатегорияРиска")), "")
        if text(row.get("КатегорияРиска")) and not values["risk_category"]:
            self.event("unknown_risk_category", "КатегорияРиска", row["КатегорияРиска"])
        kind = normalized(row.get("ВидОбъекта"))
        values["kind"] = self.kinds.get(KIND_ALIASES.get(kind, kind))
        if values["assignment_number"] and not values["assignment_date"]:
            values["assignment_date"] = values["case_started"]
        if kind and values["kind"] is None:
            self.event("unresolved_construction_kind", "ВидОбъекта", row["ВидОбъекта"])
        department = self.integer(row.get("КодОтдела"), "КодОтдела")
        values["department"] = self.departments.get(department)
        if department is not None and values["department"] is None:
            self.event("unknown_department", "КодОтдела", row["КодОтдела"])
        values["inspector"] = self.inspector(row.get("Инспектор"))
        for field, column in ORG_LINKS.items():
            org = self.organization(origins.get(column, source), row.get(column), column)
            values[field] = org
            if org:
                role = "is_contractor" if field.startswith("contractor") else f"is_{field}"
                # Не сбрасываем другие роли организации.
                if not getattr(org, role):
                    setattr(org, role, True)
                    org.save(update_fields=[role])
        # Отметка берётся из факта архивирования/списания, не из зашитой даты.
        values["is_archived"] = bool(values["archive_note"]) or values["is_written_off"]
        return values

    def import_objects(self):
        self.progress("Объекты, разрешения и экспертизы")
        for source, table in (("main", "Объекты"), ("js", "ОбъектыЖС")):
            for key, row in self.source_rows(table, lambda r: json_key(text(r.get("Код")), district_key(r.get("Район")))):
                obj = self.existing(table, key, row, ConstructionObject)
                code = self.integer(row.get("Код"), "Код", required=True)
                district = self.districts.get(district_key(row.get("Район")))
                if district is None:
                    raise LegacyError(f"{self.context}: район объекта не найден: {row.get('Район')}")
                main = self.main_objects.get((code, district.pk)) if source == "js" else None
                merge = bool(main and SequenceMatcher(None, text(main[1].get("НаимОбъекта")).lower(),
                                                      text(row.get("НаимОбъекта")).lower()).ratio() >= 0.8)
                if obj is None:
                    effective = filled(main[1], row) if merge else row
                    origins = {c: "main" for c, v in main[1].items() if text(v)} if merge else {}
                    values = self.object_values(effective, source, origins)
                    if not values["name"]:
                        values["name"] = f"Объект №{code} (без названия)"
                        self.event("missing_name", "НаимОбъекта", code)
                    if merge:
                        obj = main[0]
                        self.fill_object(obj, values)
                        flags = {f: v for f, v in values.items() if f in OBJECT_BOOLEANS and v
                                 and not text(main[1].get(OBJECT_BOOLEANS[f])) and not getattr(obj, f)}
                        if values["is_archived"] and not obj.is_archived:
                            flags["is_archived"] = True
                        if flags:
                            self.save(obj, flags)
                    else:
                        obj = self.save(ConstructionObject(), {
                            **values, "district": district, "legacy_code": code, **self.legacy(source, key, row)})
                    if main and not merge:
                        self.event("object_key_conflict_needs_review", "НаимОбъекта", row.get("НаимОбъекта"))
                    self.children(obj, effective)
                    self.link(table, key, row, obj, merged=merge, needs_review=bool(main and not merge))
                self.objects[source, code, district.pk] = obj
                if source == "main":
                    self.main_objects[code, district.pk] = (obj, row)

    def children(self, obj, row):
        for seq in range(1, 5):
            suffix = "" if seq == 1 else str(seq)
            mapping = {"number": f"НомРазр{suffix}", "issue_date": f"ДатаРазр{suffix}",
                       "valid_until": "СрокДейстрРазр4" if seq == 4 else f"СрокДействРазр{suffix}",
                       "extended_until": "РазрПролДо3" if seq == 3 else f"РазрПродлДо{suffix}",
                       "issued_by": "РазрВыдано4" if seq == 4 else f"РазрешенВыдано{suffix}"}
            if not any(text(row.get(c)) for c in mapping.values()):
                continue
            values = {field: self.date(row.get(column), column) if field in ("issue_date", "valid_until", "extended_until")
                      else text(row.get(column)) for field, column in mapping.items()}
            permit = obj.permits.filter(seq=seq).first()
            if permit:
                self.fill_object(permit, values)
            else:
                self.save(Permit(object=obj, seq=seq), values)
        for kind, column, issuer in (("project", "Экспертиза", "ЭкспертизаВыдана"),
                                     ("project", "Экспертиза2", "ЭкспертизаВыдана2"),
                                     ("ecological", "НомЭколЭксперт", "ВыданоЭкологЭксперт")):
            values = {"kind": kind, "conclusion": text(row.get(column)), "issued_by": text(row.get(issuer))}
            if not (values["conclusion"] or values["issued_by"]) or obj.expertises.filter(**values).exists():
                continue
            incomplete = obj.expertises.filter(kind=kind, conclusion=values["conclusion"], issued_by="").first()
            if not incomplete and values["issued_by"]:
                incomplete = obj.expertises.filter(kind=kind, conclusion="", issued_by=values["issued_by"]).first()
            if incomplete:
                self.fill_object(incomplete, values)
            else:
                self.save(Expertise(object=obj), values)
