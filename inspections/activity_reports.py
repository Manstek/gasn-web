from collections import Counter
from datetime import datetime, time

from django.db.models import Prefetch, Q
from django.utils import timezone

from core.models import ConstructionObject, LegacySource, WorkType
from core.object_selection import access_register_objects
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
ARTICLE_GROUPS = ("9.4", "9.5", "9.5.1", "19.5", "19.7", "20.6.1")
PROTOCOL_PARTS = {f"ч.{part}ст.{article}": f"{article} ч.{part}"
                  for article, parts in (("9.5", (1, 2, 3, 5)), ("19.5", (6,))) for part in parts}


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


def activity_rows(queryset, start, end, *, inspector=None, **_):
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
            for key, value in case_metrics(case, start, end):
                counts[key, case_work] += value

    objects = access_register_objects(ConstructionObject.objects.all(), start.year).filter(conclusion_date__range=(start, end))
    preventive = (PreventiveMeasure.objects.filter(conducted_date__range=(start, end))
                  .exclude(legacy_source=LegacySource.MAIN, act_no=""))
    refusals = (Refusal.objects.filter(date__range=(start, end)).exclude(number="")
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


def violation_rows(queryset, start, end, *, by_requirement):
    checks = (completed_checks(queryset, start, end).select_related("object")
              .prefetch_related(primary_links(), Prefetch("violations", queryset=Violation.objects.select_related(
                  "requirement", "violation_type").order_by("seq_no", "pk")))
              .order_by("date_start", "pk"))
    totals = Counter()
    for check in checks.iterator(chunk_size=250):
        counts = Counter()
        for issue in check.violations.all():
            if by_requirement and issue.requirement_id:
                group = issue.requirement.code or issue.requirement.name
            elif not by_requirement and issue.violation_type_id:
                group = str(issue.violation_type)
            else:
                group = "Без категории"
            counts[group, "found"] += 1
            if issue.fixed_date and issue.fixed_date <= end:
                counts[group, "fixed"] += 1
        inspector = check.primary_links[0].inspector.full_name if check.primary_links else ""
        for group in sorted({group for group, _ in counts}):
            found = counts[group, "found"]
            fixed = counts[group, "fixed"]
            totals["found"] += found
            totals["fixed"] += fixed
            yield (check.object.name if check.object_id else "", format_date(check.date_start), inspector,
                   check.get_kind_display(), WorkType(check_work(check)).label, group, found, fixed)
    if totals:
        yield ("Всего", "", "", "", "", "", totals["found"], totals["fixed"])


def requirement_rows(queryset, start, end, **_):
    return violation_rows(queryset, start, end, by_requirement=True)


def inspection_violation_rows(queryset, start, end, **_):
    return violation_rows(queryset, start, end, by_requirement=False)
