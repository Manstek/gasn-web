from collections import Counter

from django.db.models import Prefetch, Q

from core.models import ConstructionObject, WorkType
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


def case_metrics(case, start, end):
    article = article_group(case.article_koap, ARTICLE_GROUPS)
    if case.protocol_no and (case.protocol_date is None or start <= case.protocol_date <= end):
        yield "protocols", 1
        if article:
            yield "protocol:" + article, 1
    if case.prescription_no and (case.prescription_date is None or start <= case.prescription_date <= end):
        yield "prescriptions", 1
        executed = legacy(case, "ИсполнПредпис").casefold()
        if executed.startswith("не исполн"):
            yield "unfulfilled", 1
        elif executed.startswith("исполн") or legacy_date(case, "СрокИсполнен"):
            yield "fulfilled", 1
    if case.resolution_no and (case.resolution_date is None or start <= case.resolution_date <= end):
        yield "resolutions", 1
        if article:
            yield "resolution:" + article, 1
        if case.fine and case.fine > 0:
            yield "fines", 1
            yield "fine_amount", case.fine
    if case.paid_amount and (case.paid_date is None or start <= case.paid_date <= end):
        yield "paid_amount", case.paid_amount


def activity_rows(queryset, start, end, *, inspector=None, **_):
    checks = (completed_checks(queryset, start, end).select_related(
        "object__developer", "object__customer", "object__contractor", "object__contractor2", "object__contractor3")
        .prefetch_related("participants__organization", "admin_cases").order_by("pk"))
    counts = Counter()
    seen = {work: set() for work in WORKS}
    for check in checks.iterator(chunk_size=250):
        work = check_work(check)
        counts["checks", work] += 1
        if check.kind in (InspectionKind.PROGRAM, InspectionKind.FINAL):
            counts["scheduled", work] += 1
        elif check.kind == InspectionKind.UNSCHEDULED:
            counts["unscheduled", work] += 1
            basis = check.unscheduled_basis.casefold()
            categories = (basis,) if basis.startswith("совместно") and basis in BASES else BASES
            for key in categories:
                counts[key, work] += int(key in basis)
        for knm, msp in controlled_measures(check):
            counts["knm", work] += knm
            counts["msp", work] += msp
        if check.object_id:
            seen[work].add(check.object_id)
        for case in check.admin_cases.all():
            for key, value in case_metrics(case, start, end):
                counts[key, work] += value

    objects = ConstructionObject.objects.filter(conclusion_date__range=(start, end))
    preventive = PreventiveMeasure.objects.filter(conducted_date__range=(start, end))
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
    labels |= {f"resolution:{a}": f"Постановления по ст. {a}" for a in ARTICLE_GROUPS}
    for metric, label in labels.items():
        if metric == "objects":
            yield (label, *(len(seen[work]) for work in WORKS), len(set.union(*seen.values())))
        else:
            values = [counts[metric, work] for work in WORKS]
            yield label, *values, sum(values)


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
