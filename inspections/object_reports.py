from collections import Counter, defaultdict
from django.db.models import Case, Exists, F, IntegerField, OuterRef, Q, Subquery, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast

from core.construction_classes import ConstructionClass
from core.models import LegacySource, WorkType
from core.object_selection import access_register_objects, supervised_objects
from .act_pdf import format_date, lines
from .journal_pdf import number_and_date
from .models import Inspection, InspectionKind, Suspension


DISTRICT_CLASSES = {
    ConstructionClass.HOUSING: "1.Объекты жилищного назначения",
    ConstructionClass.CIVIL: "2.Объекты гражданского назначения",
    ConstructionClass.INDUSTRIAL: "3.Объекты промышленного назначения",
    ConstructionClass.INFRASTRUCTURE: "4.Объекты инженерной инфраструктуры",
}


def objects_at(queryset, end):
    return (supervised_objects(queryset, end.year).filter(Q(case_started__lte=end) | Q(case_started__isnull=True))
            .select_related("district", "kind", "inspector", "department", "developer", "contractor"))


def with_progress(queryset, end):
    suspension = Suspension.objects.filter(object_id=OuterRef("pk"), suspended_date__lte=end).filter(
        Q(resumed_date__isnull=True) | Q(resumed_date__gt=end))
    final = Inspection.objects.filter(object_id=OuterRef("pk"), kind=InspectionKind.FINAL,
                                     date_start__date__lte=end).exclude(result="").order_by("-date_start", "-pk")
    return queryset.annotate(
        suspended_on=Subquery(suspension.order_by("-suspended_date", "-pk").values("suspended_date")[:1]),
        final_on=Subquery(final.values("date_start")[:1]),
    )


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


def access_frozen_status(events, end):
    undated_legacy = Q(legacy_source=LegacySource.MAIN, suspended_date__isnull=True)
    still_frozen = Q(suspended_date__isnull=False) & (Q(resumed_date__isnull=True) | Q(resumed_date__gt=end))
    # Access берёт состояние из строки с максимальным НомПП. Новые записи идут первыми.
    latest = (events.filter(Q(suspended_date__lte=end) | undated_legacy)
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


def progress_status(obj, end):
    if obj.conclusion_date and obj.conclusion_date <= end:
        return "concluded"
    if obj.suspended_on:
        return "frozen"
    if obj.final_on or obj.state.strip().casefold() == "итоговая проведена":
        return "final"
    if not obj.start_date or obj.start_date > end:
        return "not_started"
    return "ongoing"


def object_totals(records, group_by, end):
    groups = defaultdict(Counter)
    for obj in records.iterator(chunk_size=250):
        stats = groups[group_by(obj)]
        stats[progress_status(obj, end)] += 1
        stats["total"] += 1
    states = ("total", "frozen", "not_started", "final", "concluded", "ongoing")
    total = Counter()
    for keys, values in sorted(groups.items()):
        total.update(values)
        yield (*keys, *(values[state] for state in states))
    if groups:
        yield ("Всего", "", *(total[state] for state in states))


def district_rows(queryset, start, end, **_):
    source_result = Q(legacy_extra__has_key="Результат") & ~Q(legacy_extra__Результат=None)
    final_checks = Inspection.objects.filter(
        object_id=OuterRef("pk"), kind=InspectionKind.FINAL, date_start__date__lte=end,
        legacy_source__in=("", LegacySource.MAIN), legacy_code_offset=0,
    ).filter(~Q(result="") | source_result)
    source_archive = Q(legacy_extra__has_key="СданоВАрхив") & ~Q(legacy_extra__СданоВАрхив=None)
    records = (access_register_objects(queryset, end.year).filter(is_not_supervised=False)
               .filter(Q(legacy_source=LegacySource.MAIN) | Q(case_started__lte=end) | Q(case_started__isnull=True))
               .select_related("district", "kind")
               .annotate(frozen=access_frozen_status(access_suspensions(), end), has_final=Exists(final_checks),
                         source_archive=source_archive))
    fields = ("total", "frozen", "not_started", "final", "concluded")
    groups = defaultdict(Counter)
    for obj in records.iterator(chunk_size=250):
        label = DISTRICT_CLASSES.get(obj.effective_construction_class, "")
        stats = groups[obj.district.name, label]
        stats["total"] += 1
        concluded = obj.conclusion_date is not None and obj.conclusion_date <= end
        if concluded:
            stats["concluded"] += 1
        if obj.frozen:
            stats["frozen"] += 1
        elif obj.has_final and not concluded and not obj.in_archive and not obj.source_archive:
            stats["final"] += 1
        elif obj.start_date is None or (not obj.legacy_source and obj.start_date > end):
            stats["not_started"] += 1

    total = Counter()
    for group, stats in sorted(groups.items()):
        total.update(stats)
        yield (*group, *(stats[field] for field in fields))
    if groups:
        yield ("Итого", "", *(total[field] for field in fields))


def inspector_object_rows(queryset, start, end, **_):
    records = with_progress(objects_at(queryset, end).filter(inspector__isnull=False), end)
    return object_totals(records, lambda obj: (str(obj.department or ""), obj.inspector.full_name), end)


def construction_rows(queryset, start, end, **_):
    records = (queryset.filter(is_not_supervised=False, is_written_off=False, case_started__lte=end).exclude(case_number="")
               .filter(Q(conclusion_date__isnull=True) | Q(conclusion_date__gte=start))
               .select_related("district", "kind", "developer", "contractor").order_by("district__name", "name", "pk"))
    for obj in records.iterator(chunk_size=250):
        contractor = obj.contractor if obj.contractor_id else None
        yield (obj.district.name, object_class(obj), obj.name, obj.address, developer_name(obj),
               (contractor.full_name or contractor.short_name) if contractor else "", format_date(obj.start_date), measure(obj))


def work_type_rows(queryset, start, end, **_):
    groups = defaultdict(Counter)
    records = with_progress(objects_at(queryset, end), end)
    for obj in records.iterator(chunk_size=250):
        label = obj.get_work_type_display() or obj.work_type_raw or "Не указано"
        counts = groups[object_class(obj), label]
        counts["total"] += 1
        counts[progress_status(obj, end)] += 1
    total = Counter()
    for key, counts in sorted(groups.items()):
        total.update(counts)
        yield (*key, counts["total"], counts["frozen"], counts["not_started"])
    if groups:
        yield ("Всего", "", total["total"], total["frozen"], total["not_started"])


def purpose_rows(queryset, start, end, **_):
    counts = defaultdict(Counter)
    for obj in objects_at(queryset, end).iterator(chunk_size=250):
        name = object_class(obj)
        department = obj.department.code if obj.department_id else None
        kind = str(obj.kind) if obj.kind_id else name
        counts[name, kind][department if department in (1, 2, 3, 4) else None] += 1
    total = Counter()
    for group, values in sorted(counts.items()):
        total.update(values)
        yield (*group, *(values[i] for i in (1, 2, 3, 4, None)), sum(values.values()))
    if counts:
        yield ("Всего", "", *(total[i] for i in (1, 2, 3, 4, None)), sum(total.values()))


def final_inspection_rows(queryset, start, end, **_):
    records = with_progress(objects_at(queryset, end), end).filter(
        Q(final_on__date__gte=start) | Q(final_on__isnull=True, state__iexact="итоговая проведена")
    ).order_by("department__name", "inspector__full_name", "name", "pk")
    for obj in records.iterator(chunk_size=250):
        if progress_status(obj, end) == "final":
            yield (str(obj.department or ""), str(obj.inspector or ""), obj.case_number, obj.name,
                   obj.address, developer_name(obj), format_date(obj.final_on))
