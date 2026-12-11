from django.db.models import F, Q
from reportlab.lib import colors
from reportlab.platypus import LongTable, PageBreak

from .act_pdf import PrintDocument, format_date, legacy, lines
from .models import InspectionKind


def program_checks(obj, variant):
    all_checks = obj.inspections.all()
    offset = 0
    if variant == "original" and obj.program_corrected_date:
        offset = (all_checks.filter(legacy_code_offset__gt=0).order_by("legacy_code_offset")
                  .values_list("legacy_code_offset", flat=True).first()) or 0
    return (all_checks.filter(legacy_code_offset=offset).exclude(kind=InspectionKind.UNSCHEDULED).filter(
        Q(kind__in=[InspectionKind.PROGRAM, InspectionKind.FINAL]) | Q(program_date__isnull=False))
        .order_by(F("program_date").asc(nulls_last=True), F("date_start").asc(nulls_last=True), "pk"))


def add_object_fields(pdf, obj):
    pdf.field("Номер дела", obj.case_number)
    pdf.field("Наименование объекта", obj.name)
    pdf.field("Адрес объекта", obj.address)
    pdf.field("Вид работ", obj.get_work_type_display() or obj.work_type_raw)
    if obj.developer_id:
        org = obj.developer
        pdf.field("Застройщик", org.full_name or org.short_name)
        pdf.field("ИНН / ОГРН", lines(org.inn, org.ogrn))
        pdf.field("Почтовый адрес", " ".join(filter(None, (org.postal_code, org.postal_address))))
    for permit in obj.permits.all():
        pdf.field("Разрешение", lines(f"№ {permit.number} от {format_date(permit.issue_date)}",
                                     format_date(permit.extended_until or permit.valid_until), permit.issued_by))
    for expertise in obj.expertises.all():
        pdf.field(str(expertise.get_kind_display()).capitalize(), lines(expertise.conclusion, expertise.issued_by))
    pdf.field("Этажность", obj.floors)
    pdf.field("Прочие характеристики", obj.other_characteristics)


def render_program(obj, variant):
    corrected = variant == "correction"
    title = "Программа проведения проверок" + (" (корректировка)" if corrected else "")
    pdf = PrintDocument(title)
    add_object_fields(pdf, obj)
    pdf.field("Категория риска", obj.get_risk_category_display())
    pdf.field("Дата программы", format_date(obj.program_corrected_date if corrected else obj.program_date))
    pdf.field("Утверждена", lines(obj.program_approver_position, obj.program_approver))
    if obj.program_endorser or obj.program_endorser_position:
        pdf.field("Завизирована", lines(obj.program_endorser_position, obj.program_endorser))
    if corrected:
        pdf.field("Основание корректировки", obj.program_change_reason)
    headers = ("№", "Вид КНМ", "Предмет КНМ", "Событие или этап", "Начало", "Срок, ч", "Документы")
    data = [headers]
    for number, check in enumerate(program_checks(obj, variant), 1):
        data.append((number, check.get_form_display() or check.knm_type, check.program_subject or check.subject,
                     check.program_event, format_date(check.program_date or check.date_start),
                     check.time_spent, check.provided_documents))
    pdf.story.append(PageBreak())
    pdf.story.append(pdf.paragraph(title, "head"))
    if len(data) == 1:
        pdf.story.append(pdf.paragraph("Этапы программы пока не указаны."))
    else:
        rows = [[pdf.paragraph(value if value is not None else " ", "small") for value in row] for row in data]
        widths = [19, 62, 96, 95, 55, 37, 131]
        pdf.story.append(LongTable(rows, colWidths=[pdf.doc.width * width / sum(widths) for width in widths],
                                   repeatRows=1, splitInRow=1, style=[
                                       ("GRID", (0, 0), (-1, -1), .4, colors.grey),
                                       ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                       ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                                   ]))
    return pdf.build()


def render_conclusion(obj):
    pdf = PrintDocument("Заключение о соответствии построенного, реконструированного объекта")
    pdf.field("Номер заключения", obj.conclusion_number)
    pdf.field("Дата выдачи", format_date(obj.conclusion_date))
    add_object_fields(pdf, obj)
    pdf.field("Начало строительства", format_date(obj.start_date))
    pdf.field("Окончание строительства", format_date(obj.actual_date))
    pdf.field("Особые отметки", obj.special_marks)
    if obj.project_code:
        detail = f"Соответствует требованиям проектной документации № {obj.project_code}"
        if obj.project_author:
            detail += f", разработанной {obj.project_author}"
        pdf.section("Заключение по проектной документации", detail + ".")
    final = obj.inspections.filter(kind=InspectionKind.FINAL, date_start__date__lte=obj.conclusion_date).first()
    if final:
        pdf.field("Акт итоговой проверки", lines(f"№ {final.number}" if final.number else "",
                                                format_date(final.act_date or final.date_start)))
        approval = legacy(obj, "УтвержденоПриказом")
        if approval:
            pdf.field("Утверждено приказом", approval)
        for inspector in final.inspectors.all():
            pdf.field("Проверяющий", lines(inspector.position_in_act or inspector.position, inspector.full_name))
    return pdf.build()
