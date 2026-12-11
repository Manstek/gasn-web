"""Вторая очередь: акты, проверяющие, участники и выявленные нарушения."""
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
import re

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from core.models import Inspector, LegacyRecord, LegacySkip
from inspections.models import (Inspection, InspectionInspector, InspectionParticipant, MandatoryRequirement,
                                NormativeDocument, Violation, ViolationType)
from .importer import Importer, string_fields
from .reader import LegacyError, district_key, fingerprint, json_key, normalized, text


ACT_FIELDS = {
    "kind_raw": "ВидПров", "knm_type": "ВидКНМ", "unscheduled_basis": "ОсновВнепрогр",
    "place": "МестоСоставления", "work_type": "ВидРаботАкт", "subject": "ПредметПроверки",
    "order": "ПриказНаПроверку", "works_on_day": "НаДеньПроверки", "text": "Текст",
    "no_violations": "БезНаруш", "unfulfilled_prescription": "НеиспПредпис", "proposals": "Предложен",
    "result": "Результат", "erknm_code": "КодЕРКНМ", "qr_code": "QRCode", "notes": "Примечан",
    "program_subject": "ПредметПроверки1", "program_event": "ПредметПроверки", "provided_documents": "ПредстДокум",
}
VIOLATION_FIELDS = {
    "text": "Наруш", "wording": "Формулировка", "place": "МестоНаруш", "clause": "ПозицНормДок",
    "tech_regulation_ref": "СсылкаТехрегламент", "allowed_deviation": "ДопустОткл",
    "actual_deviation": "ФактичОткл", "classification": "Классификац", "violator": "КтоНарушил",
    "article_koap": "СтатьяКРФ", "notes": "Примечан",
}
OFFSETS = (10000, 20000, 50000, 70000, 100000, 110000)
WORD = r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?"
PERSON = re.compile(rf"{WORD}\s+{WORD}\s+{WORD}|{WORD}\s+[А-ЯЁ]\s*\.?\s*[А-ЯЁ]\s*\.?|{WORD}")


def person_key(value):
    return re.sub(r"\s*\.\s*", ".", normalized(value)).rstrip(".,; ")


class InspectionImporter(Importer):
    EXTRA_TABLES = ("Акты", "АктыЖС", "ТаблНаруш", "ТаблНарушЖС")

    def run(self):
        for table in self.EXTRA_TABLES:
            self.dump.rows(table)
            required = {"КодПров", "Код", "Район", "ДатаПроверки"} if table.startswith("Акты") else {
                "КодНаруш", "КодПров", "Наруш"}
            missing = required - set(self.dump.tables[table][1])
            if missing:
                raise LegacyError(f"{table}: отсутствуют обязательные столбцы: {', '.join(sorted(missing))}")
        report = super().run()
        extra_records = list(LegacyRecord.objects.filter(table__in=self.EXTRA_TABLES))
        self.records.update({(r.table, r.key): r for r in extra_records})
        self.skips = {(r.table, r.key): r for r in LegacySkip.objects.filter(table__in=self.EXTRA_TABLES)}
        if self.skips.keys() & self.records.keys():
            raise LegacyError("Исходная строка одновременно есть среди перенесённых и пропущенных")
        for model in (Inspection, Violation):
            ct = ContentType.objects.get_for_model(model)
            self.content_types[model] = ct
            self.targets[model] = model.objects.in_bulk({r.object_id for r in extra_records if r.content_type_id == ct.pk})
        self.skip_reasons = defaultdict(Counter)
        self.acts = {}
        self.main_acts = {}
        self.object_resolutions = Counter()
        self.violation_resolutions = Counter()
        self.name_aliases = defaultdict(set)
        self.prepare_names()
        self.import_acts()
        self.import_violations()
        report.update({
            "stage": "inspections",
            "tables": {t: {"read": len(self.dump.rows(t)), **self.counts[t]} for t in (*self.TABLES, *self.EXTRA_TABLES)},
            "extra_inspectors": dict(self.counts["ИнспекторыВнеСправочника"]),
            "skipped_reasons": {t: dict(c) for t, c in self.skip_reasons.items()},
            "object_resolutions": dict(self.object_resolutions),
            "violation_resolutions": dict(self.violation_resolutions),
            "event_summary": dict(Counter(e["reason"] for e in self.events)), "events": self.events,
        })
        report["model_counts"].update({m._meta.label: m.objects.count() for m in (
            Inspector, LegacyRecord, LegacySkip, Inspection, InspectionInspector, InspectionParticipant, Violation)})
        return report

    def previous_outcome(self, table, key, row, model):
        self.context = (table, key)
        skipped = self.skips.get((table, key))
        if skipped:
            if skipped.fingerprint != fingerprint(row):
                raise LegacyError(f"{table} {key}: пропущенная исходная строка изменилась после импорта")
            self.counts[table]["skipped_reused"] += 1
            self.skip_reasons[table][skipped.reason] += 1
            return True, None
        obj = self.existing(table, key, row, model)
        return obj is not None, obj

    def skip(self, table, key, row, reason):
        obj = LegacySkip.objects.create(table=table, key=key, source_data=row, fingerprint=fingerprint(row), reason=reason)
        self.skips[table, key] = obj
        self.counts[table]["skipped"] += 1
        self.skip_reasons[table][reason] += 1

    def dt(self, value, column):
        if not text(value):
            return None
        try:
            result = datetime.fromisoformat(text(value))
            if 1980 <= result.year <= 2040:
                return timezone.make_aware(result, timezone.get_default_timezone()) if timezone.is_naive(result) else result
        except ValueError:
            pass
        self.event("invalid_date", column, value)
        return None

    def positive(self, value, column):
        result = self.integer(value, column)
        if result is not None and result < 0:
            self.event("negative_integer", column, value)
            return None
        return result

    def district(self, value):
        key = district_key(value)
        # Две проверенные опечатки из актов, обе обозначают г. Липецк.
        key = {"г.л ипецк": "г.липецк", "г.ипецк": "г.липецк"}.get(key, key)
        return self.districts.get(key)

    def resolve_object(self, row, source):
        district = self.district(row.get("Район"))
        code = self.integer(row.get("Код"), "Код")
        if district is None or code is None:
            return None, district, 0, "missing_code_or_district"
        other = "js" if source == "main" else "main"
        for candidate_source in (source, other):
            obj = self.objects.get((candidate_source, code, district.pk))
            if obj:
                return obj, district, 0, "direct" if candidate_source == source else "other_source"
        candidates = {}
        for offset in OFFSETS:
            if code <= offset:
                continue
            for candidate_source in (source, other):
                obj = self.objects.get((candidate_source, code - offset, district.pk))
                if obj:
                    candidates.setdefault(obj.pk, (obj, offset))
                    break  # в пределах одного кода собственный источник имеет приоритет
        if len(candidates) == 1:
            obj, offset = next(iter(candidates.values()))
            return obj, district, offset, "offset"
        if candidates:
            self.event("ambiguous_object_offset", "Код", row.get("Код"))
        return None, district, 0, "ambiguous_offset" if candidates else "not_found"

    def prepare_names(self):
        for alias, ids in self.aliases.items():
            self.name_aliases[person_key(alias)].update(ids)
        for record in self.records.values():
            if record.table not in ("Исполнители", "Исполнители1"):
                continue
            for column in ("ИсполнитДП", "ИсполнитРП", "ИсполнитПП"):
                if text(record.source_data.get(column)):
                    self.name_aliases[person_key(record.source_data[column])].add(record.object_id)
        # Сначала полные ФИО: инициалы не должны породить второй неполный профиль.
        self.full_name_hints = defaultdict(set)
        for source, table in (("main", "Акты"), ("js", "АктыЖС")):
            for row in self.dump.rows(table):
                for column in ("ФИОПровер", "Провер2", "Провер3", "Провер4"):
                    for token in self.person_tokens(row.get(column)) or []:
                        if re.fullmatch(rf"{WORD}\s+{WORD}\s+{WORD}", token):
                            parts = token.split()
                            self.full_name_hints[person_key(parts[0])].add(token)
                            self.full_name_hints[person_key(f"{parts[0]} {parts[1][0]}.{parts[2][0]}.")].add(token)

    def person_tokens(self, value):
        raw = text(value)
        if not raw:
            return []
        matches = list(PERSON.finditer(raw))
        end = 0
        for match in matches:
            if raw[end:match.start()].strip(" \t\r\n,;."):
                return None
            end = match.end()
        if raw[end:].strip(" \t\r\n,;."):
            return None
        return [m.group().strip() for m in matches]

    def find_person(self, value, source, create=False):
        key = person_key(value)
        candidates = self.name_aliases.get(key, set())
        if len(candidates) == 1:
            return self.inspectors[next(iter(candidates))]
        if candidates:
            self.event("ambiguous_inspector", "проверяющий", value)
            return None
        hints = self.full_name_hints.get(key, set())
        if len(hints) == 1:
            return self.find_person(next(iter(hints)), source, create=create)
        parts = value.split()
        if len(parts) == 3 and all(re.fullmatch(WORD, p) for p in parts):
            # Однобуквенные опечатки допускаются только у уникального полного ФИО
            # с той же фамилией и инициалами; иные имена не подменяются.
            similar = [o for o in self.inspectors.values() if len(o.full_name.split()) == 3
                       and normalized(o.full_name.split()[0]) == normalized(parts[0])
                       and [p[0].casefold() for p in o.full_name.split()[1:]] == [p[0].casefold() for p in parts[1:]]
                       and SequenceMatcher(None, normalized(o.full_name), normalized(value)).ratio() >= 0.95]
            if len(similar) == 1:
                self.name_aliases[key].add(similar[0].pk)
                self.event("inspector_typo_matched", "проверяющий", value)
                return similar[0]
            if len(similar) > 1:
                self.event("ambiguous_inspector_typo", "проверяющий", value)
                return None
        if not create:
            return None
        if not re.fullmatch(rf"{WORD}(?:\s+{WORD}\s+{WORD}|\s+[А-ЯЁ]\s*\.\s*[А-ЯЁ]\s*\.?)?", value):
            return None
        synthetic_key = json_key(value)
        obj = self.save(Inspector(), {"full_name": value, "short_name": parts[0], "is_active": False,
                                     **self.legacy(source, json_key("unlisted", value), {"Инспектор": value})})
        self.link("ИнспекторыВнеСправочника", synthetic_key, {"Инспектор": value}, obj, needs_review=True)
        self.inspectors[obj.pk] = obj
        self.aliases[normalized(value)].add(obj.pk)
        self.name_aliases[key].add(obj.pk)
        self.name_aliases[person_key(parts[0])].add(obj.pk)
        if len(parts) == 3:
            self.name_aliases[person_key(f"{parts[0]} {parts[1][0]}.{parts[2][0]}.")].add(obj.pk)
        self.event("created_retired_inspector_needs_review", "проверяющий", value)
        return obj

    def act_inspectors(self, value, source):
        raw = text(value)
        if not raw:
            return []
        mapped = self.inspector_map.get(raw, raw)
        if mapped is None:
            return []
        direct = self.name_aliases.get(person_key(mapped), set())
        if len(direct) == 1:
            return [self.inspectors[next(iter(direct))]]
        tokens = self.person_tokens(mapped)
        if tokens is None:
            # Старое свободное поле иногда содержит фразу с падежной формой ФИО.
            matches = {pk for alias, ids in self.name_aliases.items() if len(alias.split()) == 3
                       and re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", person_key(mapped)) for pk in ids}
            if len(matches) == 1:
                return [self.inspectors[next(iter(matches))]]
            self.event("unresolved_inspector", "проверяющий", raw)
            return []
        result = []
        for token in tokens:
            obj = self.find_person(token, source, create=True)
            if obj and obj not in result:
                result.append(obj)
            elif obj is None:
                self.event("unresolved_inspector", "проверяющий", token)
        return result

    def import_acts(self):
        self.progress("Акты и участники проверок")
        for source, table in (("main", "Акты"), ("js", "АктыЖС")):
            for key, row in self.source_rows(table, lambda r: json_key(text(r.get("КодПров")))):
                code = text(row.get("КодПров"))
                if not code:
                    raise LegacyError(f"{table}: пустой КодПров")
                done, act = self.previous_outcome(table, key, row, Inspection)
                if not done:
                    obj, district, offset, resolution = self.resolve_object(row, source)
                    self.object_resolutions[f"{source}:{resolution}"] += 1
                    start = self.dt(row.get("ДатаПроверки"), "ДатаПроверки")
                    if obj is None and (start is None or start.year < 2016):
                        self.skip(table, key, row, "orphan_inspection_before_2016" if start else "orphan_inspection_without_valid_date")
                        self.acts[source, code] = None
                        if source == "main":
                            self.main_acts[code] = (None, row)
                        continue
                    if obj is None:
                        self.event("inspection_without_object", "Код", row.get("Код"))
                    main = self.main_acts.get(code) if source == "js" else None
                    merge = bool(main and main[0] and obj is not None and main[0].object_id == obj.pk
                                 and self.same_day(main[1], row))
                    if merge:
                        act = main[0]  # Основной акт имеет приоритет, его поля не дополняем.
                    else:
                        values = string_fields(row, ACT_FIELDS)
                        kind = normalized(row.get("ВидПров"))
                        values["kind"] = "unscheduled" if kind.startswith("внепрограммная") else (
                            "program" if kind.startswith("программная") else "final" if kind == "итоговая" else "other" if kind else "")
                        forms = {form for value in (normalized(row.get("ВидКНМ")), kind)
                                 for needle, form in (("документарная", "documentary"), ("ыездная", "onsite")) if needle in value}
                        values["form"] = next(iter(forms)) if len(forms) == 1 else ""
                        if len(forms) > 1:
                            self.event("conflicting_inspection_form", "ВидКНМ / ВидПров",
                                       {"ВидКНМ": row.get("ВидКНМ"), "ВидПров": row.get("ВидПров")})
                        values.update({"object": obj, "district": district, "date_start": start,
                                       "date_end": self.dt(row.get("ОкончанПроверки"), "ОкончанПроверки"),
                                       "act_date": self.dt(row.get("ДатаСостАкта"), "ДатаСостАкта"),
                                       "program_date": self.date(row.get("ДатаПроверкиПрограмн"), "ДатаПроверкиПрограмн"),
                                       "prescription_deadline": self.date(row.get("СрокПредпис"), "СрокПредпис"),
                                       "number": self.positive(row.get("НомАкта"), "НомАкта"),
                                       "time_spent": self.positive(row.get("ЗатратыВрем"), "ЗатратыВрем"),
                                       "legacy_code_offset": offset, "is_archived": bool(obj and obj.is_archived),
                                       **self.legacy(source, key, row)})
                        if main and main[0]:
                            self.event("inspection_key_conflict", "КодПров", code)
                        act = self.save(Inspection(), values)
                        self.act_children(act, row, source)
                    self.link(table, key, row, act, merged=merge)
                self.acts[source, code] = act
                if source == "main":
                    self.main_acts[code] = (act, row)

    @staticmethod
    def same_day(main, extra):
        a, b = text(main.get("ДатаПроверки")), text(extra.get("ДатаПроверки"))
        if a and b:
            try:
                return datetime.fromisoformat(a).date() == datetime.fromisoformat(b).date()
            except ValueError:
                return False
        if a or b:
            return False
        shared = main.keys() & extra.keys() - {"rowguid"}
        return all(text(main.get(k)) == text(extra.get(k)) for k in shared)

    def act_children(self, act, row, source):
        inspectors = []
        for column in ("ФИОПровер", "Провер2", "Провер3", "Провер4", "Проверяющий2"):
            for inspector in self.act_inspectors(row.get(column), source):
                if inspector.pk not in inspectors:
                    inspectors.append(inspector.pk)
        for seq, pk in enumerate(inspectors, 1):
            self.save(InspectionInspector(inspection=act, inspector_id=pk), {"seq": seq})
        for seq in range(1, 6):
            column = f"Присутств{seq}" if seq <= 2 else f"Присутст{seq}"
            self.participant(act, "present", seq, row.get(column), row.get(f"ДолжнПрисутст{seq}"))
        for seq in range(3, 7):
            self.participant(act, "contractor", seq + 3, row.get(f"Подрядчик{seq}"), row.get(f"ДолжнПодрядчика{seq}"))
        for seq, name, position in ((14, "ФИОЛица", "ДолжЛица"), (15, "ФИОЭксперт", "Эксперт"),
                                     (16, "ФИОСпециалиста", "ДолжностьСпециалиста"), (17, "ФИОСтроит", None)):
            self.participant(act, "other", seq, row.get(name), row.get(position) if position else None)
        for seq, obj_field, suffix in ((10, "customer", "Зак"), (11, "contractor", "Под"),
                                        (12, "contractor2", "Под2"), (13, "contractor3", "Под3")):
            values = {"act_number": text(row.get(f"НомерАкта{suffix}")), "order": text(row.get(f"Приказ{suffix}")),
                      "erknm_code": text(row.get(f"КодЕРКНМ{suffix}"))}
            if any(values.values()):
                self.save(InspectionParticipant(inspection=act, seq=seq, role="customer" if suffix == "Зак" else "contractor",
                                               organization=getattr(act.object, obj_field) if act.object else None), values)

    def participant(self, act, role, seq, name, position):
        if text(name) or text(position):
            self.save(InspectionParticipant(inspection=act, role=role, seq=seq),
                      {"full_name": text(name), "position": text(position)})

    def resolve_inspection(self, source, code):
        if not text(code):
            return None, "missing_inspection_code"
        own = (source, text(code))
        if own in self.acts:
            return self.acts[own], "own_source" if self.acts[own] else "parent_inspection_skipped"
        other = ("js" if source == "main" else "main", text(code))
        if other in self.acts:
            return self.acts[other], "other_source" if self.acts[other] else "parent_inspection_skipped"
        return None, "inspection_not_found"

    def import_violations(self):
        self.progress("Выявленные нарушения")
        main_by_text = {}
        types = {str(o.legacy_code): o for o in ViolationType.objects.all()}
        requirements = {normalized(o.code): o for o in MandatoryRequirement.objects.all()}
        document_candidates = defaultdict(set)
        document_objects = {}
        for document in NormativeDocument.objects.all():
            document_objects[document.pk] = document
            for alias in (document.code, f"{document.short_name} {document.code}",
                          f"{document.short_name}-{document.code}", document.full_name):
                if text(alias):
                    document_candidates[normalized(alias)].add(document.pk)
        documents = {alias: document_objects[next(iter(ids))] for alias, ids in document_candidates.items() if len(ids) == 1}
        for source, table in (("main", "ТаблНаруш"), ("js", "ТаблНарушЖС")):
            for key, row in self.source_rows(table, lambda r: json_key(text(r.get("КодНаруш")))):
                if not text(row.get("КодНаруш")):
                    raise LegacyError(f"{table}: пустой КодНаруш")
                done, violation = self.previous_outcome(table, key, row, Violation)
                act, resolution = self.resolve_inspection(source, row.get("КодПров"))
                if not done:
                    self.violation_resolutions[f"{source}:{resolution}"] += 1
                    if act is None:
                        self.skip(table, key, row, resolution)
                        continue
                    content = text(row.get("Наруш"))
                    merged = main_by_text.get((act.pk, content)) if source == "js" and content else None
                    if merged:
                        violation = merged
                    else:
                        values = string_fields(row, VIOLATION_FIELDS)
                        values.update({"inspection": act, "seq_no": self.positive(row.get("НомПП"), "НомПП"),
                                       "deadline": self.date(row.get("СрокИсполнен"), "СрокИсполнен"),
                                       "fixed_date": self.date(row.get("СрокФактичВыполнен"), "СрокФактичВыполнен"),
                                       "legacy_photo_code": self.integer(row.get("КодФото"), "КодФото"),
                                       "normative_doc_text": "\n".join(dict.fromkeys(text(row.get(c)) for c in (
                                           "НормДок", "НаимНормДок") if text(row.get(c)))),
                                       "measures": "\n".join(dict.fromkeys(text(row.get(c)) for c in (
                                           "Меры", "Меры1") if text(row.get(c)))), **self.legacy(source, key, row)})
                        for field, column, lookup in (("violation_type", "КодВидаНар", types),
                                                       ("requirement", "НаимТреб", requirements),
                                                       ("normative_doc", "НормДок", documents)):
                            value = text(row.get(column))
                            values[field] = lookup.get(value if field == "violation_type" else normalized(value))
                            if value and values[field] is None:
                                if field == "normative_doc":
                                    self.event("normative_reference_kept_as_text", column, value, needs_review=False)
                                else:
                                    self.event("unresolved_" + field, column, value)
                        if not content:
                            self.event("empty_violation_text", "Наруш", None)
                        violation = self.save(Violation(), values)
                    self.link(table, key, row, violation, merged=bool(merged))
                if source == "main" and violation and text(row.get("Наруш")):
                    main_by_text.setdefault((violation.inspection_id, text(row["Наруш"])), violation)
