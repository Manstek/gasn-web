from collections import Counter, defaultdict
from decimal import Decimal

from django.db.models import Case, Count, Exists, F, IntegerField, OuterRef, Q, Subquery, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.utils import timezone

from core.construction_classes import ConstructionClass
from core.models import LegacySource, WorkType
from core.object_selection import (access_datetime_after_midnight, access_inspector_in_directory, access_numbered_objects,
                                   access_register_objects)
from .act_pdf import format_date, lines
from .journal_pdf import number_and_date
from .models import Inspection, InspectionKind, Suspension


ACCESS_CLASS_LABELS = {
    ConstructionClass.HOUSING: "1.Объекты жилищного назначения",
    ConstructionClass.CIVIL: "2.Объекты гражданского назначения",
    ConstructionClass.INDUSTRIAL: "3.Объекты промышленного назначения",
    ConstructionClass.INFRASTRUCTURE: "4.Объекты инженерной инфраструктуры",
}
ACCESS_INSPECTOR_ORDER = {
    "начальник отдела": 2,
    "заместитель начальника отдела": 3,
    "главный консультант": 4,
    "ведущий консультант": 5,
    "консультант": 6,
}
SOURCE_ARCHIVE_MARKED = Q(legacy_extra__has_key="СданоВАрхив") & ~Q(legacy_extra__СданоВАрхив=None)


def object_class(obj):
    return obj.construction_class_label or "Не указано"


def developer_name(obj):
    return (obj.developer.full_name or obj.developer.short_name) if obj.developer_id else ""


def measure(obj):
    return " ".join(str(value) for value in (obj.quantity, obj.unit) if value is not None and value != "")


def first_permit(obj):
    permit = next(iter(obj.permits.all()), None)
    return number_and_date(permit.number, format_date(permit.issue_date)) if permit else ""


def access_suspensions():
    return Suspension.objects.filter(object_id=OuterRef("pk"), legacy_source__in=("", LegacySource.MAIN))


def access_frozen_status(events, end, *, current_legacy=False):
    legacy_event = Q(legacy_source=LegacySource.MAIN)
    undecided_date = legacy_event if current_legacy else legacy_event & Q(suspended_date__isnull=True)
    future_resume = Q(resumed_date__gt=end)
    if current_legacy:
        future_resume &= ~legacy_event
    still_frozen = Q(suspended_date__isnull=False) & (Q(resumed_date__isnull=True) | future_resume)
    # Access берёт состояние из строки с максимальным НомПП. Новые записи идут первыми.
    latest = (events.filter(Q(suspended_date__lte=end) | undecided_date)
              .annotate(source_number=Cast(KeyTextTransform("НомПП", "legacy_extra"), IntegerField()),
                        frozen=Case(When(still_frozen, then=True), default=False))
              .order_by("legacy_source", F("source_number").desc(nulls_last=True),
                        F("suspended_date").desc(nulls_last=True), "-pk"))
    return Subquery(latest.values("frozen")[:1])


def frozen_rows(queryset, start, end, **_):
    events = access_suspensions()
    dated = events.filter(suspended_date__lte=end)
    # Дата в печатной форме берётся отдельно как максимум по журналу.
    records = (access_register_objects(queryset, end.year).filter(is_not_supervised=False)
               .filter(access_frozen_status(events, end))
               .annotate(suspended_on=Subquery(dated.order_by("-suspended_date").values("suspended_date")[:1]))
               .select_related("developer").prefetch_related("permits"))
    for obj in records.order_by("district__name", "name", "pk").iterator(chunk_size=250):
        yield (object_class(obj), obj.case_number, obj.name, obj.address, developer_name(obj), measure(obj),
               format_date(obj.start_date), format_date(obj.planned_date), format_date(obj.suspended_on), first_permit(obj))


def supervised_rows(queryset, start, end, **_):
    # R_242 берёт Объекты2. При пустой отметке надзора нужен код застройщика.
    source_developer = Q(legacy_extra__has_key="КодЗастр") & ~Q(legacy_extra__КодЗастр=None)
    records = (access_register_objects(queryset, end.year).filter(is_not_supervised=False)
               .filter(Q(legacy_source="") | Q(legacy_extra__НеПоднадзорнОбъект__in=("0", "1")) |
                       source_developer | Q(developer__isnull=False))
               .select_related("district", "developer").prefetch_related("permits")
               .order_by("district__name", "name", "pk"))
    for obj in records.iterator(chunk_size=250):
        yield (obj.district.name, obj.case_number, obj.name, obj.address, developer_name(obj), first_permit(obj),
               obj.get_risk_category_display())


def access_final_checks(end, *, current_legacy=False):
    source_result = Q(legacy_extra__has_key="Результат") & ~Q(legacy_extra__Результат=None)
    final_date = Q(date_start__date__lte=end)
    if current_legacy:
        final_date = ((Q(legacy_source="") & final_date) |
                      Q(legacy_source=LegacySource.MAIN, date_start__lte=timezone.now()))
    return Inspection.objects.filter(
        object_id=OuterRef("pk"), kind=InspectionKind.FINAL,
        legacy_source__in=("", LegacySource.MAIN), legacy_code_offset=0,
    ).filter(final_date).filter(~Q(result="") | source_result)


def with_access_progress(records, end, *, current_legacy=False):
    return records.annotate(
        frozen=access_frozen_status(access_suspensions(), end, current_legacy=current_legacy),
        has_final=Exists(access_final_checks(end, current_legacy=current_legacy)), source_archive=SOURCE_ARCHIVE_MARKED,
    )


def access_progress_status(obj, end, *, current_legacy=False):
    concluded = obj.conclusion_date is not None and (
        (current_legacy and obj.legacy_source == LegacySource.MAIN) or obj.conclusion_date <= end
    )
    if obj.frozen:
        return "frozen"
    if obj.has_final and not concluded and not obj.in_archive and not obj.source_archive:
        return "final"
    if obj.start_date is None or (not obj.legacy_source and obj.start_date > end):
        return "not_started"
    return "ongoing"


def district_rows(queryset, start, end, **_):
    records = (access_register_objects(queryset, end.year).filter(is_not_supervised=False)
               .filter(Q(legacy_source=LegacySource.MAIN) | Q(case_started__lte=end) | Q(case_started__isnull=True))
               .select_related("district", "kind"))
    fields = ("total", "frozen", "not_started", "final", "concluded")
    groups = defaultdict(Counter)
    for obj in with_access_progress(records, end).iterator(chunk_size=250):
        label = ACCESS_CLASS_LABELS.get(obj.effective_construction_class, "")
        stats = groups[obj.district.name, label]
        stats["total"] += 1
        if obj.conclusion_date is not None and obj.conclusion_date <= end:
            stats["concluded"] += 1
        stats[access_progress_status(obj, end)] += 1

    total = Counter()
    for group, stats in sorted(groups.items()):
        total.update(stats)
        yield (*group, *(stats[field] for field in fields))
    if groups:
        yield ("Итого", "", *(total[field] for field in fields))


def inspector_object_values(stats):
    remaining = stats["total"] - stats["frozen"] - stats["concluded"] - stats["final"] - stats["not_started"]
    return stats["total"], stats["frozen"], stats["concluded"], stats["final"], remaining, stats["not_started"]


def inspector_object_rows(queryset, start, end, **_):
    current_report = end >= timezone.localdate()
    opened = Q(case_started__lte=end) | Q(case_started__isnull=True)
    if current_report:
        opened |= Q(legacy_source=LegacySource.MAIN)
    records = (access_register_objects(queryset, end.year).filter(is_not_supervised=False, inspector__isnull=False)
               .filter(opened)
               .filter(Q(legacy_source="") | Q(inspector__legacy_source="") | Q(access_inspector_in_directory()))
               .select_related("department", "inspector"))
    departments = defaultdict(lambda: defaultdict(Counter))
    for obj in with_access_progress(records, end, current_legacy=current_report).iterator(chunk_size=250):
        dept = (obj.department.code, obj.department.name) if obj.department_id else (0, "Без отдела")
        position = ACCESS_INSPECTOR_ORDER.get(obj.inspector.position.strip().casefold(), 1)
        name = obj.inspector.short_name or obj.inspector.full_name
        stats = departments[dept][position, name]
        current_legacy = current_report and obj.legacy_source == LegacySource.MAIN
        concluded = obj.conclusion_date is not None and (current_legacy or obj.conclusion_date <= end)
        # В R_159 графы считаются независимо. Остаток выводится как разность.
        stats["total"] += 1
        stats["frozen"] += bool(obj.frozen)
        stats["concluded"] += concluded
        stats["final"] += obj.has_final and not concluded and not obj.in_archive and not obj.source_archive
        stats["not_started"] += obj.start_date is None or (not obj.legacy_source and obj.start_date > end)

    total = Counter()
    for (_, department), inspectors in sorted(departments.items()):
        subtotal = Counter()
        for (_, name), stats in sorted(inspectors.items()):
            subtotal.update(stats)
            yield (department, name, *inspector_object_values(stats))
        total.update(subtotal)
        yield (department, "Итого по отделу", *inspector_object_values(subtotal))
    if departments:
        yield ("", "Итого по инспекции", *inspector_object_values(total))


def construction_rows(queryset, start, end, **_):
    # R_155 использует Объекты и справочник районов. Верхний параметр Access имеет время 00:00.
    after_end = Q(case_started=end) & access_datetime_after_midnight("НачатоДело", end)
    records = (access_numbered_objects(queryset).filter(is_not_supervised=False, case_started__lte=end)
               .filter(Q(legacy_source="") | Q(district__legacy_code__isnull=False))
               .exclude(after_end)
               .filter(Q(conclusion_date__isnull=True) | Q(conclusion_date__gte=start))
               .select_related("district", "kind", "developer", "contractor").order_by("district__name", "name", "pk"))
    for obj in records.iterator(chunk_size=250):
        contractor = obj.contractor if obj.contractor_id else None
        category = ACCESS_CLASS_LABELS.get(obj.effective_construction_class, "")
        yield (obj.district.name, category, obj.case_number, obj.name, obj.address, developer_name(obj),
               (contractor.full_name or contractor.short_name) if contractor else "",
               format_date(obj.start_date), format_date(obj.planned_date), measure(obj))


def work_type_rows(queryset, start, end, **_):
    groups = defaultdict(Counter)
    after_end = Q(case_started=end) & access_datetime_after_midnight("НачатоДело", end)
    opened = Q(case_started__lte=end) & ~after_end
    # В R_019 ограничение по дате открытия применяется только при пустой отметке надзора.
    explicit_supervision = Q(legacy_source=LegacySource.MAIN, legacy_extra__НеПоднадзорнОбъект__in=("0", "1"))
    new_without_date = Q(legacy_source="", case_started__isnull=True)
    records = (access_register_objects(queryset, end.year).filter(is_not_supervised=False)
               .filter(opened | explicit_supervision | new_without_date).select_related("kind"))
    records = with_access_progress(records, end, current_legacy=True)
    for obj in records.iterator(chunk_size=250):
        label = ACCESS_CLASS_LABELS.get(obj.effective_construction_class, "")
        counts = groups[label]
        status = access_progress_status(obj, end, current_legacy=True)
        counts[None, "total"] += 1
        counts[None, status] += 1
        counts[obj.work_type, "total"] += 1
        counts[obj.work_type, status] += 1
        counts["area"] += Decimal(str(obj.quantity or 0))
    total = Counter()
    for label, counts in sorted(groups.items()):
        total.update(counts)
        for work in (WorkType.CONSTRUCTION, WorkType.RECONSTRUCTION):
            yield (label, work.label.capitalize(), counts[work, "total"], counts[work, "frozen"],
                   counts[work, "not_started"], "")
        yield (label, "По классу", counts[None, "total"], counts[None, "frozen"], counts[None, "not_started"],
               format(counts["area"].normalize(), "f"))
    if groups:
        yield ("Итого объектов", "", total[None, "total"], total[None, "frozen"], total[None, "not_started"],
               format(total["area"].normalize(), "f"))


def purpose_rows(queryset, start, end, **_):
    after_end = Q(case_started=end) & access_datetime_after_midnight("НачатоДело", end)
    records = (access_register_objects(queryset, end.year).filter(is_not_supervised=False)
               .filter(Q(case_started__lte=end) | Q(case_started__isnull=True)).exclude(after_end)
               .select_related("kind", "department"))
    classes = defaultdict(Counter)
    kinds = defaultdict(lambda: defaultdict(Counter))
    kind_names = {}
    departments = (1, 2, 3, 4)
    for obj in records.iterator(chunk_size=250):
        category = ACCESS_CLASS_LABELS.get(obj.effective_construction_class, "")
        department = obj.department.code if obj.department_id else None
        source_kind = obj.legacy_extra.get("ВидОбъекта")
        kind = obj.kind.name if obj.kind_id else str(source_kind or "").strip()
        kind_key = kind.casefold()
        kind_names.setdefault((category, kind_key), kind)
        kind_counts = kinds[category][kind_key]
        kind_counts[department] += 1
        kind_counts["total"] += obj.kind_id is not None or source_kind is not None
        class_counts = classes[category]
        class_counts[department] += 1
        # R_130 использует COUNT(ВидОбъекта) в строке вида и COUNT(КлассОбъекта) в подытоге класса.
        class_counts["total"] += bool(category)

    total = Counter()
    for category, class_counts in sorted(classes.items()):
        total.update(class_counts)
        for kind_key, counts in sorted(kinds[category].items()):
            yield (category, kind_names[category, kind_key], *(counts[code] for code in departments), counts["total"])
        yield (category, "Итого по классу", *(class_counts[code] for code in departments), class_counts["total"])
    if classes:
        department_totals = tuple(total[code] for code in departments)
        yield ("", "Итого объектов по отделам", *department_totals, sum(department_totals))
        yield ("", "Итого объектов по инспекции", "", "", "", "", total["total"])


def final_inspection_rows(queryset, start, end, **_):
    current_report = end >= timezone.localdate()
    checks = access_final_checks(end, current_legacy=current_report)
    latest = checks.order_by("-date_start", "-pk").values("date_start")[:1]
    prior_checks = checks.order_by().values("object_id").annotate(total=Count("pk")).values("total")
    records = (access_register_objects(queryset, end.year).filter(is_not_supervised=False, is_archived=False, archive_note="")
               .filter(Q(conclusion_date__isnull=True) | Q(legacy_source="", conclusion_date__gt=end))
               .exclude(SOURCE_ARCHIVE_MARKED)
               .alias(frozen=access_frozen_status(access_suspensions(), end, current_legacy=current_report))
               .filter(Q(frozen=False) | Q(frozen__isnull=True))
               .annotate(final_on=Subquery(latest), final_count=Subquery(prior_checks))
               .filter(final_on__isnull=False).select_related("department", "developer", "inspector")
               .order_by("department__code", "inspector__short_name", "final_on", "name", "pk"))
    if start is not None:
        records = records.filter(final_on__date__gte=start)
    for obj in records.iterator(chunk_size=250):
        inspector = (obj.inspector.short_name or obj.inspector.full_name) if obj.inspector_id else ""
        code = obj.legacy_code if obj.legacy_code is not None else obj.pk
        # R_089 печатает дату только у единственной итоговой проверки.
        printed_date = format_date(obj.final_on) if obj.final_count == 1 else ""
        yield (str(obj.department or ""), inspector, code, obj.case_number, obj.name,
               obj.address, developer_name(obj), printed_date)
