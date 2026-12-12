from collections import Counter, defaultdict
from datetime import datetime, time

from django.db.models import IntegerField, OuterRef, Prefetch, Q, Subquery
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.utils import timezone

from core.models import ConstructionObject, LegacySource, WorkType
from core.object_selection import access_datetime_after_midnight, access_inspector_in_directory, access_register_objects
from .act_pdf import format_date, legacy, legacy_date
from .controlled_parties import controlled_measures
from .koap import article_key
from .models import InspectionInspector, InspectionKind, PreventiveMeasure, Refusal, Violation


WORKS = (WorkType.CONSTRUCTION, WorkType.RECONSTRUCTION, WorkType.OVERHAUL, WorkType.OTHER)
WORK_LABELS = {label: code for code, label in WorkType.choices}
ACTIVITY = {
    "checks": "Количество проверок",
    "scheduled": "Программные и итоговые проверки",
    "unscheduled": "Внепрограммные проверки",
    "knm": "Количество КНМ",
    "msp": "Количество КНМ в отношении МСП",
    "objects": "Количество проверенных объектов",
    "protocols": "Составлено протоколов",
    "prescriptions": "Выдано предписаний",
    "fulfilled": "Исполнено предписаний",
    "unfulfilled": "Не исполнено предписаний",
    "pending": "Срок исполнения предписания не наступил",
    "resolutions": "Вынесено постановлений",
    "fines": "Наложено штрафов",
    "fine_amount": "Сумма штрафов, руб.",
    "paid_amount": "Уплачено, руб.",
    "conclusions": "Выдано заключений",
    "refusals": "Отказы в выдаче заключения",
    "preventive": "Профилактические мероприятия",
}
BASES = {
    "авар": "Проверки по авариям",
    "предпис": "Проверки исполнения предписаний",
    "жалоб": "Проверки по жалобам",
    "руковод": "Проверки по поручению руководителя",
    "прокурат": "Проверки по требованию прокуратуры",
    "совместно с прокуратурой": "Совместные проверки с прокуратурой",
    "совместно с другими органами": "Совместные проверки с другими органами",
}
ACCESS_UNSCHEDULED_BASES = {
    "аварии": "авар",
    "проверка предписания": "предпис",
    "жалобы": "жалоб",
    "поручение руководителя": "руковод",
    "поручение прокуратуры": "прокурат",
    "совместно с прокуратурой": "совместно с прокуратурой",
    "совместно с другими органами": "совместно с другими органами",
}
ARTICLE_GROUPS = ("9.4", "9.5", "9.5.1", "19.5", "19.7", "20.6.1")
PROTOCOL_PARTS = {f"ч.{part}ст.{article}": f"{article} ч.{part}"
                  for article, parts in (("9.5", (1, 2, 3, 5)), ("19.5", (6,))) for part in parts}
ACCESS_REQUIREMENT_CODES = tuple(f"ГСН48-{index}" for index in range(1, 12))
ACCESS_REQUIREMENT_MAP = {code.casefold(): code for code in ACCESS_REQUIREMENT_CODES}
ACCESS_PROGRAM_CHECKS = {"программная", "программная выездная", "программная документарная", "итоговая"}
ACCESS_VIOLATION_TYPES = {str(code): f"{code}. {label}" for code, label in enumerate((
    "Земляные работы, устройство фундаментов",
    "Монтаж несущих и ограждающих конструкций",
    "Внутренние инженерные сети и оборудование",
    "Кровельные работы",
    "Отделочные работы",
    "Наружные сети",
    "Благоустройство",
    "Организация стройплощадки (ПОС, ППР)",
    "Безопасность труда",
    "Пожарная безопасность",
    "Санитарно-эпидемиологические и экологические требования",
    "Исполнительная документация",
    "Качество строительных материалов",
    "Строительство без разрешения",
    "Эксплуатация без разрешения",
    "Строительный контроль",
    "Прочие",
), start=1)}


def primary_links():
    return Prefetch("inspector_links", queryset=InspectionInspector.objects.filter(seq=1)
                    .select_related("inspector").order_by("pk"), to_attr="primary_links")


def completed_checks(queryset, start, end):
    return queryset.filter(date_start__date__range=(start, end)).exclude(result="")


def check_work(check):
    raw = check.work_type.strip().casefold()
    object_work = check.object.work_type if check.object_id else ""
    return WORK_LABELS.get(raw) or (object_work if object_work in WORKS else WorkType.OTHER)


def article_group(article, groups):
    normalized = article_key(article)
    if "ст." in normalized:
        normalized = normalized.rsplit("ст.", 1)[-1]
    return normalized if normalized in groups else ""


def checked_object_key(check):
    if check.legacy_source == LegacySource.MAIN and "Код" in check.legacy_extra:
        # Access делает COUNT(DISTINCT Акты.Код), в том числе для актов без связанного объекта.
        code = legacy(check, "Код")
        return ("access", code) if code else None
    if check.object_id:
        obj = check.object
        if obj.legacy_source == LegacySource.MAIN and obj.legacy_code is not None:
            return "access", str(obj.legacy_code)
        return "web", obj.pk
    return None


def recorded_in_period(check, case, start, end):
    if "ДатаПроверки" in case.legacy_extra:
        value = legacy(case, "ДатаПроверки")[:10]
        if not (start.isoformat() <= value <= end.isoformat()):
            return False
    executor = legacy(case, "Исполнит")
    lead = legacy(check, "ФИОПровер")
    return not executor or not lead or executor.casefold() == lead.casefold()


def case_metrics(case, start, end):
    historical = case.legacy_source == LegacySource.MAIN
    article = article_group(case.article_koap, ARTICLE_GROUPS)
    protocol = case.protocol_date is not None if historical else bool(
        case.protocol_no and (case.protocol_date is None or start <= case.protocol_date <= end))
    prescription = case.prescription_date is not None if historical else bool(
        case.prescription_no and (case.prescription_date is None or start <= case.prescription_date <= end))
    if protocol:
        yield "protocols", 1
        part = PROTOCOL_PARTS.get(article_key(case.article_koap))
        if article:
            yield "protocol:" + article, 1
        if part:
            yield "protocol-part:" + part, 1
    fulfilled = bool(legacy_date(case, "СрокИсполнен"))
    if prescription:
        yield "prescriptions", 1
        executed = legacy(case, "ИсполнПредпис").casefold()
        if historical:
            if not fulfilled and case.legacy_extra.get("КодПротоколаНеисполненПредпис") is None:
                yield "pending", 1
        elif executed.startswith("не исполн"):
            yield "unfulfilled", 1
        else:
            fulfilled = fulfilled or executed.startswith("исполн")
            if not fulfilled and case.prescription_deadline and case.prescription_deadline > end:
                yield "pending", 1
    if fulfilled:
        yield "fulfilled", 1
    if historical and article == "9.5.1":
        article = "9.5"
    if historical:
        resolution = case.resolution_date is not None and case.fine is not None and article in ("9.4", "9.5", "19.5")
        fine = case.resolution_date is not None and case.punishment_raw.strip().casefold() == "административный штраф"
        paid = case.legacy_extra.get("Оплата") is not None
    else:
        resolution = case.resolution_no and (case.resolution_date is None or start <= case.resolution_date <= end)
        fine = resolution and case.fine is not None and case.fine > 0
        paid = case.paid_date is None or start <= case.paid_date <= end
    if resolution:
        yield "resolutions", 1
        if article:
            yield "resolution:" + article, 1
    if fine:
        yield "fines", 1
    if case.fine is not None and (historical or fine):
        yield "fine_amount", case.fine
    if paid and case.paid_amount is not None:
        yield "paid_amount", case.paid_amount


def inspection_refusal_work_types(refusals, start):
    eligible = access_register_objects(ConstructionObject.objects.all(), start.year)
    source_works = {
        (str(code), district): work
        for code, district, work in eligible.filter(legacy_source=LegacySource.MAIN)
        .values_list("legacy_code", "district_id", "work_type")
    }
    at_start = Q(legacy_source=LegacySource.MAIN, date=start) & ~access_datetime_after_midnight("ДатаРеш", start)
    refusals = refusals.exclude(legacy_source=LegacySource.JS).exclude(at_start)
    for refusal in refusals.iterator(chunk_size=250):
        if refusal.legacy_source == LegacySource.MAIN:
            check = refusal.inspection
            if check and check.legacy_source == LegacySource.MAIN:
                work = source_works.get((legacy(check, "Код"), check.district_id))
                if work in (WorkType.CONSTRUCTION, WorkType.RECONSTRUCTION):
                    yield work
        else:
            obj = refusal.object or (refusal.inspection.object if refusal.inspection_id else None)
            yield (obj.work_type if obj else "") or WorkType.OTHER


def activity_rows(queryset, start, end, *, inspector=None, inspection_summary=False, **_):
    checks = (queryset.filter(date_start__date__range=(start, end)).exclude(legacy_source=LegacySource.JS)
        .filter(~Q(result="") | Q(legacy_source=LegacySource.MAIN, legacy_extra__Результат="")).select_related(
        "object__developer", "object__customer", "object__contractor", "object__contractor2", "object__contractor3")
        .prefetch_related("participants__organization", "admin_cases").order_by("pk"))
    if (start.month, start.day) == (1, 1):
        checks = checks.exclude(legacy_source=LegacySource.MAIN,
                                date_start=timezone.make_aware(datetime.combine(start, time.min)))
    counts = Counter()
    seen = {work: set() for work in WORKS}
    for check in checks.iterator(chunk_size=250):
        historical = check.legacy_source == LegacySource.MAIN
        work = ((check.object.work_type if check.object_id and not check.legacy_code_offset else "")
                or WorkType.OTHER) if historical else check_work(check)
        counts["checks", work] += 1
        if check.kind in (InspectionKind.PROGRAM, InspectionKind.FINAL):
            counts["scheduled", work] += 1
        elif check.kind == InspectionKind.UNSCHEDULED:
            counts["unscheduled", work] += 1
            basis = check.unscheduled_basis.casefold()
            if historical and inspection_summary:
                category = ACCESS_UNSCHEDULED_BASES.get(basis.strip())
                if category:
                    counts[category, work] += 1
            else:
                categories = (basis,) if basis.startswith("совместно") and basis in BASES else BASES
                for key in categories:
                    counts[key, work] += int(key in basis)
        knm_work = WORK_LABELS.get(check.work_type.strip().casefold()) if historical and "ВидРаботАкт" in check.legacy_extra else work
        for knm, msp in controlled_measures(check):
            if not historical or knm_work in (WorkType.CONSTRUCTION, WorkType.RECONSTRUCTION):
                counts["knm", knm_work] += knm
            counts["msp", knm_work or WorkType.OTHER] += msp
        key = checked_object_key(check)
        if key is not None:
            seen[work].add(key)
        for case in check.admin_cases.all():
            if case.legacy_source == LegacySource.JS or (
                case.legacy_source == LegacySource.MAIN and not recorded_in_period(check, case, start, end)
            ):
                continue
            case_work = WORK_LABELS.get(legacy(case, "ВидРаб").casefold(), work) if case.legacy_source else work
            if inspection_summary and case.legacy_source == LegacySource.MAIN and "ВидРаб" in case.legacy_extra:
                case_work = WORK_LABELS.get(legacy(case, "ВидРаб").casefold(), WorkType.OTHER)
            for key, value in case_metrics(case, start, end):
                counts[key, case_work] += value

    objects = access_register_objects(ConstructionObject.objects.all(), start.year).filter(conclusion_date__range=(start, end))
    preventive = (PreventiveMeasure.objects.filter(conducted_date__range=(start, end))
                  .exclude(legacy_source=LegacySource.MAIN, act_no=""))
    refusal_number = ~Q(number="")
    if inspection_summary:
        objects = objects.filter(Q(legacy_source="") | Q(access_inspector_in_directory()))
        refusal_number |= Q(legacy_source=LegacySource.MAIN, legacy_extra__НомРешен="")
    refusals = (Refusal.objects.filter(date__range=(start, end)).filter(refusal_number)
                .select_related("object", "inspection__object"))
    if inspector:
        objects = objects.filter(inspector=inspector)
        preventive = preventive.filter(inspector=inspector)
        refusals = refusals.filter(Q(object__inspector=inspector) |
                                   Q(object__isnull=True, inspection__object__inspector=inspector))
    for work in objects.values_list("work_type", flat=True):
        counts["conclusions", work or WorkType.OTHER] += 1
    for work in preventive.values_list("object__work_type", flat=True):
        counts["preventive", work or WorkType.OTHER] += 1
    if inspection_summary:
        for work in inspection_refusal_work_types(refusals, start):
            counts["refusals", work] += 1
    else:
        for refusal in refusals.iterator(chunk_size=250):
            obj = refusal.object or (refusal.inspection.object if refusal.inspection_id else None)
            counts["refusals", (obj.work_type if obj else "") or WorkType.OTHER] += 1
    labels = ACTIVITY | BASES | {f"protocol:{a}": f"Протоколы по ст. {a}" for a in ARTICLE_GROUPS}
    labels |= {f"protocol-part:{part}": f"Протоколы по ст. {part}" for part in PROTOCOL_PARTS.values()}
    labels |= {f"resolution:{a}": f"Постановления по ст. {a}" for a in ARTICLE_GROUPS}
    for metric, label in labels.items():
        if metric == "objects":
            yield (label, *(len(seen[work]) for work in WORKS), len(set.union(*seen.values())))
        else:
            values = [counts[metric, work] for work in WORKS]
            yield label, *values, sum(values)


def executor_activity_rows(queryset, start, end, *, inspector=None, **_):
    values = {row[0]: row for row in activity_rows(queryset, start, end, inspector=inspector)}
    activities = [ACTIVITY[k] for k in ("checks", "scheduled", "unscheduled")]
    activities += list(BASES.values())
    activities += [ACTIVITY[k] for k in ("knm", "preventive", "prescriptions", "fulfilled", "pending", "protocols")]
    activities += [f"Протоколы по ст. {article}" for article in (
        "9.4", "9.5 ч.1", "9.5 ч.2", "9.5 ч.3", "19.5 ч.6", "9.5 ч.5", "9.5.1", "19.7", "20.6.1",
    )]
    activities += [ACTIVITY["resolutions"], *(f"Постановления по ст. {a}" for a in ("9.4", "9.5", "19.5"))]
    activities += [ACTIVITY[k] for k in ("fines", "fine_amount", "paid_amount", "conclusions", "refusals", "msp", "objects")]
    for label in activities:
        _, construction, reconstruction, overhaul, _, total = values[label]
        if label in (ACTIVITY["msp"], ACTIVITY["objects"]):
            yield label, "", "", "", total
        else:
            yield label, construction, reconstruction, overhaul, total


def inspection_activity_rows(queryset, start, end, **_):
    values = {row[0]: row for row in activity_rows(queryset, start, end, inspection_summary=True)}
    activities = [ACTIVITY[k] for k in ("checks", "scheduled", "unscheduled")]
    activities += list(BASES.values())
    activities += [ACTIVITY[k] for k in ("prescriptions", "fulfilled", "protocols")]
    protocol_rows = [f"Протоколы по ст. {article}" for article in (
        "9.4", "9.5 ч.1", "9.5 ч.2", "9.5 ч.3", "19.5 ч.6", "9.5 ч.5", "9.5.1", "20.6.1",
    )]
    resolution_rows = [f"Постановления по ст. {article}" for article in ("9.4", "9.5", "19.5")]
    activities += protocol_rows + [ACTIVITY["resolutions"], *resolution_rows]
    activities += [ACTIVITY[k] for k in ("fines", "fine_amount", "paid_amount", "conclusions", "refusals")]
    for label in activities:
        _, construction, reconstruction, overhaul, _, total = values[label]
        if label == ACTIVITY["resolutions"]:
            construction, reconstruction, overhaul = map(sum, zip(*(values[key][1:4] for key in resolution_rows)))
        if label == "Протоколы по ст. 20.6.1":
            overhaul = 0
        if label in protocol_rows or label in resolution_rows or label in (ACTIVITY["resolutions"], ACTIVITY["refusals"]):
            total = construction + reconstruction + overhaul
        yield label, construction, reconstruction, overhaul, total


def violation_breakdown(counts, category_order):
    observed_codes = {code for code, _ in counts if code}
    codes = [code for code in category_order if code in observed_codes]
    codes.extend(sorted(observed_codes.difference(category_order)))
    return "\n".join(f"{code}: {counts[code, 'found']} / {counts[code, 'fixed']}" for code in codes)


def requirement_category(issue):
    code = (issue.requirement.code if issue.requirement_id else legacy(issue, "НаимТреб")).strip()
    return ACCESS_REQUIREMENT_MAP.get(code.casefold()) or (code if issue.legacy_source != LegacySource.MAIN else "")


def inspection_category(issue):
    kind = issue.violation_type
    code = str(kind.legacy_code) if kind and kind.legacy_code is not None else legacy(issue, "КодВидаНар")
    return ACCESS_VIOLATION_TYPES.get(code) or (kind.name if kind and issue.legacy_source != LegacySource.MAIN else "")


def access_violation_report_rows(queryset, start, end, category, category_order, *, include_result=False):
    source_result = Q(legacy_extra__has_key="Результат") & ~Q(legacy_extra__Результат=None)
    end_at_midnight = timezone.make_aware(datetime.combine(end, time.min))
    after_end = Q(legacy_source=LegacySource.MAIN, date_start__gt=end_at_midnight)
    late_fix = Q(fixed_date=end) & access_datetime_after_midnight("СрокФактичВыполнен", end)
    report_issues = (Violation.objects.filter(legacy_source__in=("", LegacySource.MAIN))
                     .select_related("requirement", "violation_type")
                     .annotate(fixed_by_end=Q(fixed_date__lte=end) & ~late_fix))
    source_objects = ConstructionObject.objects.filter(
        legacy_source=LegacySource.MAIN, legacy_code=OuterRef("report_object_code"), district_id=OuterRef("district_id"),
    )
    checks = (queryset.filter(legacy_source__in=("", LegacySource.MAIN), date_start__date__range=(start, end))
              .filter(~Q(result="") | source_result).exclude(after_end).select_related("object")
              .alias(report_object_code=Cast(KeyTextTransform("Код", "legacy_extra"), IntegerField()))
              .annotate(source_name=Subquery(source_objects.values("name")[:1]),
                        source_work=Subquery(source_objects.values("work_type_raw")[:1]))
              .prefetch_related(Prefetch("violations", queryset=report_issues, to_attr="report_issues"))
              .order_by("date_start", "pk"))

    by_work = defaultdict(Counter)
    for check in checks.iterator(chunk_size=250):
        historical = check.legacy_source == LegacySource.MAIN
        if historical:
            program = legacy(check, "ВидПров").casefold() in ACCESS_PROGRAM_CHECKS
        else:
            program = check.kind in (InspectionKind.PROGRAM, InspectionKind.FINAL)
        group = "Программная проверка" if program else "Внепрограммная проверка"
        # Access связывает акт с объектом по исходному коду без смещения и району.
        if historical and "Код" in check.legacy_extra:
            name, work = check.source_name or "", check.source_work or ""
        else:
            name = check.object.name if check.object_id else ""
            work = WorkType(check_work(check)).label

        counts = Counter()
        for issue in check.report_issues:
            legacy_issue = issue.legacy_source == LegacySource.MAIN
            # В итоговой графе Access использует COUNT(НомПП), а в разбивке — COUNT по коду категории.
            counts[None, "found"] += not legacy_issue or issue.seq_no is not None
            counts[None, "fixed"] += bool(issue.fixed_by_end)
            code = category(issue)
            if code:
                counts[code, "found"] += 1
                counts[code, "fixed"] += bool(issue.fixed_by_end)

        by_work[group, work].update(counts)
        code = legacy(check, "КодПров") or str(check.pk)
        result_cell = (check.result,) if include_result else ()
        yield (code, name, format_date(check.date_start), group, work, *result_cell,
               violation_breakdown(counts, category_order), counts[None, "found"], counts[None, "fixed"])

    empty_result = ("",) if include_result else ()
    by_group = defaultdict(Counter)
    for (group, work), counts in sorted(by_work.items()):
        by_group[group].update(counts)
        yield ("", "Итого по виду работ", "", group, work, *empty_result,
               violation_breakdown(counts, category_order), counts[None, "found"], counts[None, "fixed"])
    total = Counter()
    for group, counts in sorted(by_group.items()):
        total.update(counts)
        yield ("", "Итого по виду проверки", "", group, "", *empty_result,
               violation_breakdown(counts, category_order), counts[None, "found"], counts[None, "fixed"])
    if by_work:
        yield ("", "Всего", "", "", "", *empty_result,
               violation_breakdown(total, category_order), total[None, "found"], total[None, "fixed"])


def requirement_rows(queryset, start, end, **_):
    return access_violation_report_rows(queryset, start, end, requirement_category, ACCESS_REQUIREMENT_CODES)


def inspection_violation_rows(queryset, start, end, **_):
    return access_violation_report_rows(queryset, start, end, inspection_category,
                                        tuple(ACCESS_VIOLATION_TYPES.values()), include_result=True)
