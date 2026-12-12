from django.db.models import Case, DateTimeField, F, Q, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Coalesce, Trim
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import CondPageBreak, KeepTogether, LongTable, Table

from core.models import Expertise, Inspector, LegacyRecord, LegacySource, WorkType
from .act_pdf import PrintDocument, format_date, legacy, legacy_date, lines
from .models import InspectionKind


def program_checks(obj, variant):
    all_checks = obj.inspections.all()
    offset = 0
    if variant == "original" and obj.program_corrected_date:
        offset = (all_checks.filter(legacy_code_offset__gt=0).order_by("legacy_code_offset")
                  .values_list("legacy_code_offset", flat=True).first()) or 0
    legacy = Q(legacy_source="main") & ~Q(kind_raw="") & ~Q(kind_raw__istartswith="внепрограммная")
    current = Q(legacy_source="") & ~Q(kind=InspectionKind.UNSCHEDULED) & (
        Q(kind__in=[InspectionKind.PROGRAM, InspectionKind.FINAL]) | Q(program_date__isnull=False))
    date_order = Case(When(legacy_source="main", then=F("date_start")),
                      default=Coalesce(Cast("program_date", DateTimeField()), "date_start"))
    return all_checks.filter(legacy | current, legacy_code_offset=offset).order_by(date_order.asc(nulls_first=True), "pk")


def add_object_fields(pdf, obj):
    pdf.field("Номер дела", obj.case_number)
    pdf.field("Наименование объекта", obj.name)
    pdf.field("Адрес объекта", obj.address)
    pdf.field("Вид работ", obj.get_work_type_display() or obj.work_type_raw)
    if obj.developer_id:
        org = obj.developer
        pdf.field("Застройщик", org.full_name_dative or org.full_name or org.short_name)
        pdf.field("ИНН / ОГРН", lines(f"ИНН {org.inn}" if org.inn else "", f"ОГРН {org.ogrn}" if org.ogrn else ""))
        pdf.field("Почтовый адрес", " ".join(filter(None, (org.postal_code, org.postal_address))))
        if org.bank_details:
            pdf.field("Банковские реквизиты", org.bank_details)
        if org.head_phone:
            pdf.field("Телефон", org.head_phone)
        if org.fax:
            pdf.field("Факс", org.fax)
    for permit in obj.permits.all():
        number = f"№ {permit.number}" if permit.number else ""
        issued = f"от {format_date(permit.issue_date)}" if permit.issue_date else ""
        valid = permit.extended_until or permit.valid_until
        pdf.field("Разрешение", lines(" ".join(filter(None, (number, issued))),
                                     f"Срок действия: {format_date(valid)}" if valid else "", permit.issued_by))
    expertises = list(obj.expertises.all())
    for expertise in expertises:
        pdf.field(str(expertise.get_kind_display()).capitalize(), lines(expertise.conclusion, expertise.issued_by))
    if obj.legacy_source == LegacySource.MAIN and not any(e.kind == Expertise.Kind.ECOLOGICAL for e in expertises):
        pdf.field("Экологическая экспертиза", "не требуется")
    pdf.field("Этажность", obj.floors)
    pdf.field("Прочие характеристики", obj.other_characteristics)


def program_signatory(obj, column, name, position, *, approval):
    source_name = legacy(obj, column)
    if source_name and name:
        person = Inspector.objects.filter(short_name__iexact=source_name, full_name=name).first()
        if person:
            name = person.name_with_initials or name
            if position in ("", person.position, person.position_full):
                position = person.position if approval else person.position_full or person.position
    return position, name


def render_program(obj, variant):
    corrected = variant == "correction"
    title = "Программа проведения проверок" + (" (корректировка)" if corrected else "")
    pdf = PrintDocument(title)
    approver_position, approver_name = program_signatory(
        obj, "ПрограммаУтверждена", obj.program_approver, obj.program_approver_position, approval=True)
    pdf.field("Утверждаю", lines(approver_position, "__________________  " + approver_name,
                                 format_date(obj.program_corrected_date if corrected else obj.program_date)))
    pdf.field("Номер дела", obj.case_number)
    pdf.field("Экземпляр №", "")
    pdf.field("1. Объект капитального строительства", lines(obj.name, obj.address))
    if obj.developer_id:
        org = obj.developer
        pdf.field("2. Застройщик", lines(org.full_name or org.short_name,
                                        f"ИНН {org.inn}  ОГРН {org.ogrn}",
                                        " ".join(filter(None, (org.postal_code, org.postal_address))),
                                        org.bank_details))
    characteristics = " ".join(str(value) for value in (obj.quantity, obj.unit) if value is not None and value != "")
    pdf.field("3. Основные проектные характеристики", lines(characteristics,
                  f"Количество этажей: {obj.floors}" if obj.floors else "", obj.other_characteristics))
    for permit in obj.permits.all():
        pdf.field("4. Разрешение на строительство", lines(f"№ {permit.number} от {format_date(permit.issue_date)}",
                  permit.issued_by, f"Срок действия: {format_date(permit.extended_until or permit.valid_until)}"))
    for expertise in obj.expertises.all():
        pdf.field("6. Экологическая экспертиза" if expertise.kind == "ecological" else "5. Экспертиза проектной документации",
                  lines(expertise.conclusion, expertise.issued_by))
    pdf.field("Категория риска", obj.get_risk_category_display())
    pdf.field("7. Начало работ", format_date(obj.start_date))
    pdf.field("8. Окончание работ", format_date(obj.planned_date))
    if corrected:
        pdf.field("9. Основания для внесения изменений", obj.program_change_reason)
    headers = ("№", "Вид КНМ", "Предмет КНМ", "Событие, являющееся основанием для проведения КНМ",
               "Примерная дата проведения КНМ", "Срок", "Перечень документов")
    data = [headers]
    for number, check in enumerate(program_checks(obj, variant), 1):
        if check.legacy_source:
            kind = check.knm_type
            subject = check.program_subject
            scheduled = check.date_start
        else:
            kind = {"onsite": "Выездная проверка", "documentary": "Документарная проверка"}.get(check.form, check.knm_type)
            subject = check.program_subject or check.subject
            scheduled = check.program_date or check.date_start
        duration = f"{check.time_spent} час." if check.time_spent is not None else ""
        data.append((number, kind, subject, check.program_event, format_date(scheduled), duration, check.provided_documents))
    pdf.story.append(CondPageBreak(120))
    pdf.story.append(pdf.paragraph(title, "head"))
    if len(data) == 1:
        pdf.story.append(pdf.paragraph("Этапы программы пока не указаны."))
    else:
        pdf.styles["program_cell"] = ParagraphStyle("ProgramCell", parent=pdf.styles["small"], leading=10)
        rows = [[pdf.paragraph(value if value is not None else " ", "program_cell") for value in row] for row in data]
        widths = [342, 1356, 2046, 2901, 1191, 1071, 1401]
        pdf.story.append(LongTable(rows, colWidths=[pdf.doc.width * width / sum(widths) for width in widths],
                                   repeatRows=1, splitInRow=1, style=[
                                       ("GRID", (0, 0), (-1, -1), .4, colors.grey),
                                       ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                       ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                                   ]))
    if obj.inspector_id:
        inspector = obj.inspector
        pdf.field("Программу составил", lines(inspector.position, inspector.name_with_initials or inspector.full_name))
    if obj.program_endorser or obj.program_endorser_position:
        pdf.field("Согласовано", lines(*program_signatory(
            obj, "ПрограммаЗавизирована", obj.program_endorser, obj.program_endorser_position, approval=False)))
    signature = ["должность", "подпись", "расшифровка подписи"]
    signature_table = Table([[pdf.paragraph("__________________", "small") for _ in signature],
                             [pdf.paragraph(field, "small") for field in signature]],
                            colWidths=[pdf.doc.width / 3] * 3, style=[("TOPPADDING", (0, 0), (-1, -1), 0)])
    pdf.story.append(KeepTogether([
        pdf.paragraph("Один экземпляр программы получил", "section"),
        signature_table,
        pdf.paragraph("«____» __________ _____ г.    __________________________________\n"
                      "реквизиты документа о представительстве", "small"),
    ]))
    return pdf.build()


def conclusion_inspection(obj):
    checks = obj.inspections.all()
    if obj.legacy_source == LegacySource.MAIN:
        # R_027 joins the original act by object and district and uses the ZOS flag.
        marked = (checks.filter(legacy_source=LegacySource.MAIN, legacy_code_offset=0)
                  .alias(conclusion_mark=Trim(KeyTextTransform("АктЗаключение", "legacy_extra")))
                  .filter(conclusion_mark__iexact="Да")
                  .order_by(F("act_date").desc(nulls_last=True), F("date_start").desc(nulls_last=True), "-pk")
                  .first())
        if marked:
            return marked
        checks = checks.filter(legacy_source="")
    return checks.filter(kind=InspectionKind.FINAL, date_start__date__lte=obj.conclusion_date).order_by("-date_start", "-pk").first()


def render_conclusion(obj):
    work = {WorkType.CONSTRUCTION: ("построенного объекта", "строительства"),
            WorkType.RECONSTRUCTION: ("реконструированного объекта", "реконструкции")}
    title, work_name = work.get(obj.work_type, ("построенного, реконструированного объекта", "строительства"))
    pdf = PrintDocument(f"Заключение о соответствии {title}")
    pdf.field("Номер заключения", obj.conclusion_number)
    pdf.field("Дата выдачи", format_date(obj.conclusion_date))
    pdf.field("Место выдачи", "г. Липецк")
    pdf.field("Экземпляр №", "_______")
    add_object_fields(pdf, obj)
    pdf.field(f"Начало {work_name}", format_date(obj.start_date))
    pdf.field(f"Окончание {work_name}", legacy_date(obj, "ДатаСдачи") or format_date(obj.actual_date))
    pdf.field("Особые отметки", obj.special_marks)
    statements = []
    if obj.project_code:
        detail = f"Соответствует требованиям проектной документации № {obj.project_code}"
        if obj.project_author:
            detail += f", разработанной {obj.project_author}"
        statements.append(detail)
    if work_docs := legacy(obj, "НомРабДокум"):
        detail = f"Соответствует требованиям рабочей документации № {work_docs}"
        if author := legacy(obj, "РазрабПроектДокум"):
            detail += f", разработанной {author}"
        statements.append(detail)
    if statements:
        pdf.section("Заключение по документации", lines(*statements))

    final = conclusion_inspection(obj)
    if final:
        final_date = final.act_date if final.legacy_source == LegacySource.MAIN else final.act_date or final.date_start
        pdf.field("Акт итоговой проверки", " ".join(filter(None, (f"№ {final.number}" if final.number else "",
                                                                f"от {format_date(final_date)}" if final_date else ""))))
    approver = legacy(obj, "ЗаключенУтверждено")
    if approver:
        # A merged inspector can have multiple original names and positions in Access.
        source = (LegacyRecord.objects.filter(table="Исполнители", source_data__ИсполнитКоротк__iexact=approver)
                  .order_by("pk").values_list("source_data", flat=True).first())
        if source is not None:
            approval = lines(source.get("ДолжностьПП"), source.get("ИсполнитСИнициал"))
        else:
            signatory = Inspector.objects.filter(short_name__iexact=approver).order_by("pk").first()
            approval = lines(signatory.position_prepositional, signatory.name_with_initials or signatory.full_name) if signatory else approver
        pdf.field("Утверждено приказом", lines(approval, "от ___ __________ 20___ года № ____"))

    if final and final.legacy_source == LegacySource.MAIN:
        if obj.inspector_id:
            pdf.field("Исполнитель", lines(obj.inspector.position, obj.inspector.full_name))
        names = [name for key in ("Провер2", "Провер3", "Провер4") if (name := legacy(final, key))]
        positions = dict(Inspector.objects.filter(full_name__in=names).values_list("full_name", "position"))
        for name in names:
            pdf.field("Проверяющий", lines(positions.get(name), name))
    elif final:
        for link in final.inspector_links.select_related("inspector").order_by("seq", "pk"):
            inspector = link.inspector
            pdf.field("Проверяющий", lines(inspector.position_in_act or inspector.position, inspector.full_name))
    pdf.story.append(KeepTogether([
        pdf.paragraph("Экземпляр заключения получил", "section"),
        pdf.paragraph("«____» __________ _____ г.    __________________________________\n"
                      "реквизиты документа о представительстве", "small"),
    ]))
    return pdf.build()
