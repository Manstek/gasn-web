from datetime import date

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET
from reportlab.lib.pagesizes import A4

from core.models import ConstructionObject, District, Inspector
from inspections import activity_reports, object_reports
from inspections.journal_admin import JournalPeriod
from inspections.journal_pdf import render_journal
from inspections.models import Inspection
from .permissions import can_view
from .views import context, pdf_response


ACTIVITY_COLUMNS = ("Показатель", "Строительство", "Реконструкция", "Капремонт", "Итого")
VIOLATION_COLUMNS = ("Код проверки", "Объект", "Дата проверки", "Вид проверки", "Вид работ")
REPORTS = {
    "executor-activity": ("Показатели деятельности по исполнителям",
                          ("Наименование показателя", "Строительство", "Реконструкция", "Капремонт", "Итого"),
                          (44, 13, 13, 12, 10), activity_reports.executor_activity_rows),
    "executor-violations": ("Количество нарушений по исполнителям",
                            (*VIOLATION_COLUMNS, "По требованиям (выявлено / устранено)", "Выявлено", "Устранено"),
                            (10, 26, 10, 15, 13, 18, 9, 9), activity_reports.requirement_rows),
    "executor-work-types": ("Сведения об объектах вид работ",
                            ("Класс объекта", "Вид работ", "Всего объектов", "Заморожено", "Не начато", "Площадь"),
                            (30, 20, 12, 12, 12, 14), object_reports.work_type_rows),
    "frozen-objects": ("Отчёт по замороженным объектам",
                       ("Класс", "Дело", "Объект", "Адрес", "Застройщик", "Мощность", "Начало", "План ввода",
                        "Дата приостановки", "Разрешение"),
                       (13, 10, 22, 16, 15, 11, 10, 10, 15, 13), object_reports.frozen_rows),
    "supervised-objects": ("Перечень поднадзорных объектов",
                           ("Район", "Дело", "Объект", "Адрес", "Застройщик", "Разрешение", "Категория риска"),
                           (13, 10, 23, 18, 15, 12, 12), object_reports.supervised_rows),
    "district-summary": ("Сведения по районам",
                         ("Район", "Класс объекта", "Количество", "Замороженные", "Не начаты",
                          "Итоговые проведены", "Выданы заключения"),
                         (17, 26, 10, 12, 10, 12, 12), object_reports.district_rows),
    "district-construction": ("Строящиеся объекты по районам",
                              ("Район", "Класс", "Дело", "Объект", "Адрес", "Застройщик", "Подрядчик",
                               "Начало", "План ввода", "Мощность"),
                              (17, 16, 10, 21, 17, 15, 15, 10, 10, 11), object_reports.construction_rows),
    "objects-by-executor": ("Сведения об объектах по исполнителям",
                            ("Отдел", "Инспектор", "Поднадзорные", "Замороженные", "Выданы заключения",
                             "Итоговые проведены", "Остаток", "Не начаты"),
                            (26, 15, 11, 11, 12, 12, 8, 8), object_reports.inspector_object_rows),
    "objects-by-purpose": ("Сведения об объектах по назначению по отделам",
                           ("Класс", "Вид объекта", "Жилищный", "Промышленный", "Гражданский", "Спецнадзор", "Итого"),
                           (27, 24, 10, 11, 10, 10, 8), object_reports.purpose_rows),
    "final-inspections": ("Сведения об итоговых проверках",
                          ("Отдел", "Инспектор", "Код объекта", "Дело", "Объект", "Адрес", "Застройщик", "Дата проверки"),
                          (16, 13, 9, 10, 22, 17, 15, 11), object_reports.final_inspection_rows),
    "inspection-activity": ("Отчёт по инспекции", ACTIVITY_COLUMNS, (42, 15, 15, 14, 14),
                            activity_reports.inspection_activity_rows),
    "inspection-violations": ("Количество нарушений по инспекции",
                              (*VIOLATION_COLUMNS, "Результат", "По видам (выявлено / устранено)",
                               "Выявлено", "Устранено"),
                              (10, 24, 10, 13, 12, 16, 22, 9, 9), activity_reports.inspection_violation_rows),
}
CHECK_REPORTS = {"executor-activity", "executor-violations", "inspection-activity", "inspection-violations"}
ACTIVITY_REPORTS = {"executor-activity", "inspection-activity"}
DISTRICT_REPORTS = {"district-summary", "district-construction", "supervised-objects", "frozen-objects"}
AS_OF_REPORTS = {"executor-work-types", "frozen-objects", "supervised-objects",
                 "district-summary", "objects-by-executor", "objects-by-purpose"}


def report_allowed(user, key):
    models = ["core.constructionobject"]
    if key in CHECK_REPORTS or key == "final-inspections":
        models.append("inspections.inspection")
    if key in ACTIVITY_REPORTS:
        models.extend(("inspections.admincase", "inspections.preventivemeasure", "inspections.refusal"))
    if key in ("executor-violations", "inspection-violations"):
        models.append("inspections.violation")
    return all(can_view(user, model) for model in models)


class ReportPeriod(JournalPeriod):
    inspector = forms.ModelChoiceField(label="Инспектор", queryset=Inspector.objects.order_by("full_name"), required=False)
    district = forms.ModelChoiceField(label="Район", queryset=District.objects.order_by("name"), required=False)

    def __init__(self, data, *, key):
        today = timezone.localdate()
        end = date(today.year, 12, 31) if key == "inspection-activity" else today
        super().__init__(data, initial={"start": date(today.year, 1, 1), "end": end})
        if key in AS_OF_REPORTS:
            del self.fields["start"]
            self.fields["end"].label = "По состоянию на"
        elif key == "final-inspections":
            self.initial.pop("start")
            self.fields["start"].required = False
            self.fields["end"].label = "По состоянию на"
        if key.startswith("executor-"):
            self.fields["inspector"].required = True
        elif key != "objects-by-executor":
            del self.fields["inspector"]
        if key not in DISTRICT_REPORTS:
            del self.fields["district"]


@login_required
@require_GET
def report(request, key):
    if key not in REPORTS:
        raise Http404
    if not report_allowed(request.user, key):
        raise PermissionDenied
    spec = REPORTS[key]
    form = ReportPeriod(request.GET or None, key=key)
    notes = {
        "inspection-activity": "Проверки и административные дела отбираются по дате проверки.",
        "executor-activity": "По началу завершённой проверки. Для старых КНМ используются коды ЕРКНМ и сохранённые признаки МСП.",
        "final-inspections": "Оставьте начальную дату пустой, чтобы включить итоговые проверки прошлых лет.",
    }.get(key, "")
    if form.is_valid():
        end = form.cleaned_data["end"]
        start = form.cleaned_data.get("start")
        if start is None and key != "final-inspections":
            start = date(end.year, 1, 1)
        inspector = form.cleaned_data.get("inspector")
        district = form.cleaned_data.get("district")
        model = Inspection if key in CHECK_REPORTS else ConstructionObject
        queryset = model.objects.all()
        if inspector:
            if model is Inspection:
                queryset = queryset.filter(inspector_links__seq=1, inspector_links__inspector=inspector).distinct()
            else:
                queryset = queryset.filter(inspector=inspector)
        if district:
            queryset = queryset.filter(district=district)
        pdf_note = "Дата указана, если по объекту проведена одна итоговая проверка." if key == "final-inspections" else notes
        subtitle = " · ".join(filter(None, (str(inspector or ""), str(district or ""), pdf_note)))
        rows = spec[3](queryset, start, end, inspector=inspector)
        layout = {"pagesize": A4, "break_before": activity_reports.ACTIVITY["conclusions"]} if key == "executor-activity" else {}
        if start is None or key in ("executor-work-types", "objects-by-executor", "objects-by-purpose"):
            layout["as_of"] = True
        start_prefix = f"{start}-" if start is not None else ""
        return pdf_response(render_journal(key, start, end, rows, subtitle=subtitle, spec=spec, **layout),
                            f"{key}-{start_prefix}{end}.pdf")
    return render(request, "workplace/journal.html", context(
        request, nav="journals", form=form, title=spec[0], report_note=notes))
