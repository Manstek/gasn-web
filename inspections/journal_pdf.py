"""Печатные журналы из рабочего меню Access."""
from datetime import date
from io import BytesIO
import re
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer

from core.models import Expertise
from .act_pdf import PARTIES, PARTY_SEQUENCES, format_date, legacy, legacy_date, lines, register_fonts


def number_key(value):
    value = value.strip()
    if re.fullmatch(r"[+-]?[0-9]+", value):
        return (0, int(value))
    return (1, value.casefold())


def outgoing_rows(queryset, start, end):
    records = queryset.filter(date__range=(start, end)).select_related("executor")
    # В Access число хранится отдельно от печатного номера письма.
    letters = sorted(records.iterator(chunk_size=250), key=lambda letter: (
        letter.date, number_key(legacy(letter, "Ном") or letter.number.partition("/")[0]), letter.pk,
    ))
    for letter in letters:
        yield (letter.number, format_date(letter.date), letter.text or letter.subject,
               letter.addressee, letter.addressee_position, letter.reply_note or letter.reply_reference,
               legacy(letter, "Исполнит") or ((letter.executor.short_name or letter.executor.full_name) if letter.executor else ""))


def resolution_rows(queryset, start, end):
    records = queryset.filter(
        resolution_date__range=(max(start, date(2005, 1, 1)), end),
    ).exclude(resolution_no="").select_related("inspector", "inspection")
    cases = sorted(records.iterator(chunk_size=250), key=lambda case: (
        number_key(case.resolution_no), case.resolution_date, case.pk,
    ))
    for case in cases:
        # Основная2 сравнивала дату проверки самого дела, включая дела без связанного акта.
        if not case_in_source_period(case):
            continue
        yield (case.resolution_no, format_date(case.resolution_date), legacy(case, "ВходПисьмо"),
               case.legal_entity or legacy(case, "ДолжЛицо"),
               legacy(case, "Исполнит") or ((case.inspector.short_name or case.inspector.full_name) if case.inspector else ""))


def case_in_source_period(case):
    raw = legacy(case, "ДатаПроверки")
    try:
        checked = date.fromisoformat(raw[:10]) if raw else None
    except ValueError:
        return False
    if not raw and not case.legacy_source and case.inspection and case.inspection.date_start:
        checked = timezone.localtime(case.inspection.date_start).date()
    return checked is not None and checked >= date(2020, 12, 1)


def conclusion_rows(queryset, start, end):
    records = queryset.filter(conclusion_date__range=(start, end), is_written_off=False).exclude(
        conclusion_number="").exclude(case_number="").select_related(
        "developer", "inspector").order_by("conclusion_date", "conclusion_number", "pk")
    for obj in records.iterator(chunk_size=250):
        yield (obj.conclusion_number, format_date(obj.conclusion_date), obj.name, obj.address,
               (obj.developer.full_name or obj.developer.short_name) if obj.developer else "",
               obj.inspector.short_name or obj.inspector.full_name if obj.inspector else "", obj.case_number)


def unpaid_fine_rows(queryset, start, end):
    records = queryset.filter(resolution_date__range=(start, end), paid_date__isnull=True, fine__gt=0
    ).select_related("inspection__object", "inspector").order_by("resolution_date", "fine", "pk")
    index = 0
    for case in records.iterator(chunk_size=250):
        if not case_in_source_period(case):
            continue
        # SQL-функция проверяет ВСоотвСКодексом, а не отдельное поле ВидНаказ.
        # У новых дел исходного поля нет: используется введённое наказание.
        if case.legacy_source:
            if "штраф" not in legacy(case, "ВСоотвСКодексом").casefold():
                continue
        elif case.punishment != "fine" and "штраф" not in case.punishment_raw.casefold():
            continue
        index += 1
        obj = case.inspection.object if case.inspection else None
        yield (str(index), obj.case_number if obj else "", format_date(case.resolution_date),
               legacy(case, "Исполнит") or (case.inspector.full_name if case.inspector else ""),
               case.legal_entity, str(case.fine))


def unarchived_rows(queryset, start, end):
    records = queryset.filter(conclusion_date__range=(max(start, date(2017, 1, 2)), end), archive_note="").select_related(
        "inspector").order_by("inspector__full_name", "conclusion_date", "pk")
    for index, obj in enumerate(records.iterator(chunk_size=250), 1):
        yield (str(index), obj.inspector.full_name if obj.inspector else "", obj.name, obj.case_number,
               obj.conclusion_number, format_date(obj.conclusion_date),
               str(obj.legacy_code) if obj.legacy_code is not None else "", obj.notes)


def inspection_rows(queryset, start, end, *, executor_report=False):
    records = (queryset.filter(date_start__date__range=(start, end)).exclude(result="")
        .select_related("object", "object__inspector", *("object__" + party.organization_field for party in PARTIES))
        .prefetch_related("participants__organization", "inspector_links__inspector", "admin_cases")
        .order_by("date_start", "pk"))
    index = 0
    for act in records.iterator(chunk_size=250):
        if "совместно" in act.unscheduled_basis.casefold():
            continue
        index += 1
        obj = act.object
        officials = lines(*(row.inspector.name_with_initials or row.inspector.full_name
                           for row in act.inspector_links.all()))
        if executor_report:
            primary = next((row.inspector for row in act.inspector_links.all() if row.seq == 1), None)
            officials = (primary.name_with_initials or primary.full_name) if primary else ""
        participants = {row.seq: row for row in act.participants.all()}
        organizations, numbers, orders = [], [], []
        for party in PARTIES:
            member = participants.get(PARTY_SEQUENCES.get(party.key))
            number = ((member.act_number if member else "") or legacy(act, party.act_number)
                      if party.key != "developer" else act.number)
            order = ((member.order if member else "") or legacy(act, party.decision)
                     if party.key != "developer" else act.order)
            if number is not None and number != "":
                organization = (member.organization if member else None) or (
                    getattr(obj, party.organization_field) if obj else None)
                if organization:
                    organizations.append(organization.short_name)
                numbers.append(lines(str(number), format_date(act.date_end)))
            if order:
                orders.append(order)
        prescriptions, completion = [], []
        for case in act.admin_cases.all():
            if case.prescription_date or case.prescription_deadline or case.extended_until:
                prescriptions.append(lines(
                    (legacy(case, "ЮрЛицоДатПод") if case.legacy_source else case.legal_entity)
                    if case.prescription_date else "",
                    format_date(case.prescription_date), format_date(case.prescription_deadline),
                    f"Продлено до {format_date(case.extended_until)}" if case.extended_until else "",
                ))
            if actual := legacy_date(case, "СрокИсполнен"):
                completion.append(actual)
        yield (str(index), lines(obj.case_number if obj else "", officials), obj.name if obj else "",
               obj.address if obj else "", lines(*organizations), lines(*orders),
               lines(format_date(act.date_start, time=executor_report),
                     format_date(act.date_end, time=executor_report)), lines(*numbers),
               lines(*prescriptions), lines(*completion), "" if executor_report else act.result)


def number_and_date(number, when):
    return f"{number} от {when}" if number and when else number or when


def object_registration_rows(queryset, start, end):
    records = (queryset.filter(case_started__range=(start, end))
               .select_related("developer", "inspector").prefetch_related("permits", "expertises")
               .order_by("case_started__year", "case_started__quarter", "case_number", "case_started", "pk"))
    for index, obj in enumerate(records.iterator(chunk_size=250), 1):
        inspector = obj.inspector
        permit = next((item for item in obj.permits.all() if item.seq == 1), None)
        project = min((item for item in obj.expertises.all() if item.kind == Expertise.Kind.PROJECT),
                      key=lambda item: item.pk, default=None)
        project_code = obj.project_code
        designer = obj.project_author
        yield (
            str(index),
            lines(obj.case_number, (inspector.name_with_initials or inspector.full_name) if inspector else ""),
            obj.name, obj.address, obj.developer.short_name if obj.developer else "",
            lines(number_and_date(permit.number, format_date(permit.issue_date)),
                  f"до {format_date(permit.valid_until)}" if permit.valid_until else "",
                  permit.issued_by) if permit else "",
            lines(number_and_date(obj.start_notice_number, format_date(obj.start_notice_date)),
                  number_and_date(obj.notification_number, format_date(obj.notification_date))),
            lines(project.conclusion if project else "", project.issued_by if project else "",
                  f"Шифр проекта: {project_code}" if project_code else "",
                  f"Разработан: {designer}" if designer else ""),
            number_and_date(obj.assignment_number, format_date(obj.assignment_date)),
            format_date(obj.program_date),
        )


def completion_notice_rows(queryset, start, end):
    notice_date = "ДатаИзвещОСроках"
    registration_date = "ДатарегИзвОСроках"
    records = (queryset.filter(date_start__date__range=(start, end), legacy_extra__has_key=registration_date)
               .select_related("object__developer").prefetch_related("inspector_links__inspector"))
    registered = ((act, reg_date) for act in records.iterator(chunk_size=250)
                  if (reg_date := legacy_date(act, registration_date)))
    ordered = sorted(registered, key=lambda item: (
        legacy(item[0], notice_date), legacy(item[0], registration_date), item[0].date_start, item[0].pk,
    ))
    for index, (act, reg_date) in enumerate(ordered, 1):
        obj = act.object
        primary = next(iter(act.inspector_links.all()), None)
        inspector = primary.inspector if primary else None
        yield (
            str(index),
            lines(obj.case_number if obj else "", (inspector.name_with_initials or inspector.full_name) if inspector else ""),
            obj.name if obj else "", obj.address if obj else "",
            obj.developer.short_name if obj and obj.developer else "",
            number_and_date(legacy(act, "НомИзвещОСроках"), legacy_date(act, notice_date)),
            number_and_date(legacy(act, "РегистрНомИзвещОСроках"), reg_date),
            format_date(act.date_start),
        )


JOURNALS = {
    "outgoing": ("Журнал исходящих писем",
                 ("Исходящий №", "Дата", "Содержание", "Адресат", "Должность адресата", "Ответ на письмо", "Исполнитель"),
                 (10, 10, 35, 13, 13, 10, 9), outgoing_rows),
    "resolutions": ("Журнал постановлений",
                    ("№ постановления", "Дата", "№ входящего дела", "Юридическое или физическое лицо", "Исполнитель"),
                    (17, 14, 19, 34, 16), resolution_rows),
    "inspections": ("Журнал проверок",
                    ("№", "Дело и ответственное лицо", "Объект", "Адрес", "Застройщик, заказчик, подрядчик",
                     "Приказ", "Период проверки", "Номер и дата акта", "Предписание и срок", "Фактическое устранение",
                     "Примечание"),
                    (4, 10, 13, 11, 10, 8, 9, 8, 9, 10, 8), inspection_rows),
    "objects": ("Журнал регистрации объектов",
                ("№", "Дело и ответственное лицо", "Объект", "Адрес", "Застройщик",
                 "Разрешение на строительство", "Извещение о начале строительства",
                 "Экспертиза и проектная документация", "Приказ о\nназначении\nответственного",
                 "Дата\nпрограммы\nпроверок"),
                (3, 10, 14, 11, 9, 12, 9, 12, 11, 9), object_registration_rows),
    "completion-notices": ("Журнал извещений о сроках завершения работ",
                           ("№", "Дело и ответственное лицо", "Объект", "Адрес", "Застройщик",
                            "Номер и дата извещения", "Регистрация извещения", "Акт проверки от"),
                           (4, 12, 23, 16, 15, 12, 11, 7), completion_notice_rows),
}


JOURNALS.update({
    "inspections-by-inspector": ("Журнал проверок по исполнителю", *JOURNALS["inspections"][1:3],
                                 lambda qs, start, end: inspection_rows(qs, start, end, executor_report=True)),
    "conclusions": ("Журнал заключений", ("№ заключения", "Дата", "Объект", "Адрес", "Застройщик", "Исполнитель", "№ дела"),
                    (10, 9, 27, 20, 17, 10, 7), conclusion_rows),
    "unpaid-fines": ("Журнал неоплаченных штрафов", ("№", "№ дела объекта", "Дата постановления", "Исполнитель", "Юридическое лицо", "Штраф, ₽"),
                     (4, 12, 12, 17, 42, 13), unpaid_fine_rows),
    "unarchived-inspector": ("Несданные дела в архив по исполнителю", ("№", "Инспектор", "Объект", "№ дела", "№ заключения", "Дата заключения", "Код объекта"),
                             (4, 16, 38, 12, 10, 12, 8), lambda qs, start, end: (row[:-1] for row in unarchived_rows(qs, start, end))),
    "unarchived": ("Несданные дела в архив — инспекция", ("№", "Инспектор", "Объект", "№ дела", "№ заключения", "Дата заключения", "Код объекта", "Примечание"),
                    (4, 14, 28, 10, 10, 10, 8, 16), unarchived_rows),
})


class JournalTable(LongTable):
    def split(self, availWidth, availHeight):
        parts = super().split(availWidth, availHeight)
        if len(parts) == 2:
            # Продолжение таблицы повторяет заголовок и должно начаться с новой страницы.
            return [parts[0], PageBreak(), parts[1]]
        return parts


def render_journal(key, start, end, rows, *, subtitle="", spec=None, pagesize=None, break_before=None, as_of=False):
    register_fonts()
    title, labels, widths, _ = spec if spec is not None else JOURNALS[key]
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=pagesize or landscape(A4), leftMargin=26, rightMargin=26,
                            topMargin=26, bottomMargin=32, title=title, author="ГАСН")
    normal = ParagraphStyle("JournalBody", fontName="ActRegular", fontSize=9, leading=11)
    heading = ParagraphStyle("JournalHeading", parent=normal, fontName="ActBold")
    name = ParagraphStyle("JournalTitle", parent=heading, fontSize=17, leading=20)

    def paragraph(value, style=normal):
        text = str(value if value is not None else "").replace("\r\n", "\n").replace("\r", "\n")
        return Paragraph(escape(text).replace("\n", "<br/>"), style)

    period = f"По состоянию на {format_date(end)}" if as_of else f"{format_date(start)} – {format_date(end)}"
    story = [
        paragraph(title, name), Spacer(1, 5),
        paragraph(f"Черновик для сверки · {period}"), Spacer(1, 10),
    ]
    if subtitle:
        story.extend([paragraph(subtitle), Spacer(1, 8)])
    headers = [paragraph(label, heading) for label in labels]

    def table(records):
        return JournalTable([headers, *records], colWidths=[(doc.width - 12) * weight / sum(widths) for weight in widths],
                            repeatRows=1, splitInRow=60, style=[
                                   ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                   ("LEFTPADDING", (0, 0), (-1, 0), 4),
                                   ("RIGHTPADDING", (0, 0), (-1, 0), 4),
                                   ("GRID", (0, 0), (-1, -1), .4, colors.HexColor("#666666")),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                            ])

    records = []
    for row in rows:
        if break_before is not None and row[0] == break_before and records:
            story.extend([table(records), PageBreak()])
            records = []
        records.append([paragraph(value) for value in row])
    if records:
        story.append(table(records))
    else:
        story.append(paragraph("За выбранный период записей нет."))

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont("ActRegular", 9)
        canvas.drawRightString(document.pagesize[0] - 26, 16, f"Страница {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()
