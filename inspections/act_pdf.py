"""Печатные формы выездной и документарной проверки по структуре Access."""
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
import re
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .models import InspectionForm, InspectionKind, ParticipantRole


@dataclass(frozen=True)
class Party:
    key: str
    label: str
    organization_field: str
    aliases: tuple
    act_number: str
    decision: str
    decision_date: str
    knm_number: str
    qr_code: str


PARTIES = (
    Party("developer", "Застройщик", "developer", ("застр", "застройщик"),
          "НомАкта", "ПриказНаПроверку", "ДатаРешЗастр", "НомПровЗастр", "КодЕРКНМ"),
    Party("customer", "Заказчик", "customer", ("з", "зак", "заказчик"),
          "НомерАктаЗак", "ПриказЗак", "ДатаРешЗак", "НомПровЗак", "КодЕРКНМЗак"),
    Party("contractor", "Подрядчик", "contractor", ("под", "подрядчик", "подрядчик1"),
          "НомерАктаПод", "ПриказПод", "ДатаРешПод1", "НомПровПод", "КодЕРКНМПод"),
    Party("contractor2", "Подрядчик 2", "contractor2", ("под2", "подрядчик2"),
          "НомерАктаПод2", "ПриказПод2", "ДатаРешПод2", "НомПровПод1", "КодЕРКНМПод2"),
    Party("contractor3", "Подрядчик 3", "contractor3", ("под3", "подрядчик3"),
          "НомерАктаПод3", "ПриказПод3", "ДатаРешПод3", "НомПровПод2", "КодЕРКНМПод3"),
)

FORMS = {
    InspectionForm.ONSITE: "выездной",
    InspectionForm.DOCUMENTARY: "документарной",
}
REGISTRY_URL = "https://proverki.gov.ru/portal/public-knm/"
APPEAL_URL = "https://knd.gosuslugi.ru/"
APPEAL_NOTICE = (
    "В случае несогласия с настоящим актом Вы можете обжаловать его в течение 30 календарных дней "
    "со дня получения информации о составлении обжалуемого акта (статья 40 Федерального закона "
    "«О государственном контроле (надзоре) и муниципальном контроле в Российской Федерации») "
    "через Единый портал государственных и муниципальных услуг. "
    "Перейдите по ссылке или отсканируйте QR-код."
)
EMPTY = "____________________"
PARTY_SEQUENCES = {"customer": 10, "contractor": 11, "contractor2": 12, "contractor3": 13}
REPRESENTATIVE_SEQUENCES = {"developer": 5, "customer": 1, "contractor": 2, "contractor2": 4, "contractor3": 6}
INSPECTION_PRINT_FORMS = {
    "act": "Акт по 248-ФЗ",
    "legacy": "Акт проверки (форма «Акт новый»)",
    "mandatory": "Акт обязательного профилактического визита",
}


def violation_group(violation):
    return violation.violator.strip().casefold().replace(" ", "")


def party_options(inspection, violations, variant="act"):
    if variant == "act" and inspection.form not in FORMS:
        return []
    if variant == "mandatory" and not (inspection.mandatory_basis or inspection.mandatory_assignment
            or any(legacy(inspection, k) for k in ("ОснованиеОбПрофВиз", "НомерПроручОПФ"))):
        return []
    labels = {violation_group(v) for v in violations}
    slots = {participant.seq for participant in inspection.participants.all()}
    options = []
    for party in PARTIES:
        obj = inspection.object
        if ((obj and getattr(obj, party.organization_field + "_id"))
                or labels.intersection(party.aliases)
                or PARTY_SEQUENCES.get(party.key) in slots
                or (party.key != "developer" and legacy(inspection, party.act_number))):
            options.append(party)
    return options or [PARTIES[0]]


def legacy(inspection, key):
    return str(inspection.legacy_extra.get(key) or "").strip()


def format_date(value, *, time=False):
    if not value:
        return ""
    if isinstance(value, datetime) and timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.strftime("%d.%m.%Y %H:%M" if time else "%d.%m.%Y")


def legacy_date(inspection, key, *, time=False):
    try:
        value = datetime.fromisoformat(legacy(inspection, key))
    except ValueError:
        return ""
    return format_date(value, time=time) if 1980 <= value.year <= 2040 else ""


def registry_url(inspection, party, participant=None):
    # Access кодировал идентификатор карточки, отличный от печатного номера КНМ.
    code = inspection.erknm_code if party.key == "developer" else (
        (participant.erknm_code if participant else "") or legacy(inspection, party.qr_code)
    )
    link = registry_link(code)
    if link:
        return link
    qr = inspection.qr_code.strip()
    if party.key == "developer" and re.fullmatch(re.escape(REGISTRY_URL) + r"[0-9]{1,20}/?", qr):
        return qr
    return ""


def registry_link(code):
    code = code.strip()
    return REGISTRY_URL + code if re.fullmatch(r"[0-9]{1,20}", code) else ""


def inspector_names(inspection):
    return [", ".join(filter(None, (row.inspector.full_name, row.inspector.position)))
            for row in inspection.inspector_links.select_related("inspector").order_by("seq", "pk")]


def duration(inspection):
    return lines(
        f"Начало: {format_date(inspection.date_start, time=True) or EMPTY}",
        f"Окончание: {format_date(inspection.date_end, time=True) or EMPTY}",
    )


def protocol_available(inspection):
    return bool(inspection.protocol_number or inspection.observation_start or inspection.observation_end
        or any(legacy(inspection, k) for k in ("НомПротОсмотр", "НомПротОсмотр2", "ДатНачОсмотр",
                                                "ДатНачОсмотр2", "ДатОкончОсмотр", "ДатаОкончОсмотр2")))


def control_actions(inspection, documentary):
    groups = [
        ("Получение письменных объяснений", "ПолучПисьмОбъяс", "ДатаНачОбъяс", "ДатОконОбъяс", "РезультатОбъясн"),
        ("Истребование документов", "ИстребДокум", "ДатаНачИстреб", "ДатаОкончИстреб", "РезульИстреб"),
    ]
    if not documentary:
        groups[:0] = [
            ("Осмотр", "Осмотр", "ДатНачОсмотр", "ДатОкончОсмотр", "РезультатОсмотра"),
            ("Досмотр", "Досмотр", "ДатаНачДосмотр", "ДатаОконДосмотр", "РезДосмотр"),
            ("Опрос", "Опрос", "ДатаНачОпрос", "ДатаОконОпрос", "РезультОпрос"),
        ]
    result = []
    for label, field, start, end, outcome in groups:
        values = [legacy(inspection, field), legacy_date(inspection, start, time=True),
                  legacy_date(inspection, end, time=True), legacy(inspection, outcome)]
        if field == "Осмотр" and (inspection.protocol_number or inspection.observation_start or inspection.observation_end):
            values = [f"Протокол № {inspection.protocol_number}" if inspection.protocol_number else values[0],
                      format_date(inspection.observation_start, time=True) or values[1],
                      format_date(inspection.observation_end, time=True) or values[2],
                      inspection.observation_result or values[3]]
        if any(values):
            result.append(label + ": " + " · ".join(filter(None, values)))
    if not documentary and legacy_date(inspection, "ДатНачОсмотр2", time=True):
        result.append("Дополнительный осмотр: " + " · ".join(filter(None, (
            legacy_date(inspection, "ДатНачОсмотр2", time=True),
            legacy_date(inspection, "ДатаОкончОсмотр2", time=True),
        ))))
    return lines(*result)


def register_fonts():
    if "ActRegular" in pdfmetrics.getRegisteredFontNames():
        return
    locations = [
        (Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts", "times.ttf", "timesbd.ttf"),
        (Path("/usr/share/fonts/truetype/liberation"), "LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf"),
        (Path("/usr/share/fonts/truetype/liberation2"), "LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf"),
    ]
    for folder, normal, bold in locations:
        regular_path, bold_path = folder / normal, folder / bold
        if regular_path.is_file() and bold_path.is_file():
            pdfmetrics.registerFont(TTFont("ActRegular", str(regular_path)))
            pdfmetrics.registerFont(TTFont("ActBold", str(bold_path)))
            return
    raise RuntimeError("Для печати актов нужен Times New Roman или Liberation Serif")


def qr_drawing(link, size=78):
    widget = QrCodeWidget(link, barBorder=4, barLevel="M")
    x0, y0, x1, y1 = widget.getBounds()
    drawing = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
    drawing.add(widget)
    return drawing


def lines(*values):
    return "\n".join(str(value) for value in values if value)


class PrintDocument:
    def __init__(self, title):
        register_fonts()
        self.output = BytesIO()
        self.doc = SimpleDocTemplate(self.output, pagesize=A4, leftMargin=43, rightMargin=43, topMargin=39, bottomMargin=42,
                                title=title, author="ГАСН")
        self.styles = {
            "body": ParagraphStyle("ActBody", fontName="ActRegular", fontSize=11, leading=15, spaceAfter=6),
            "section": ParagraphStyle("ActSection", fontName="ActBold", fontSize=11, leading=14,
                                      spaceBefore=8, spaceAfter=4, keepWithNext=True),
            "head": ParagraphStyle("ActHead", fontName="ActBold", fontSize=11, leading=14, alignment=TA_CENTER),
            "title": ParagraphStyle("ActTitle", fontName="ActBold", fontSize=15, leading=19, alignment=TA_CENTER,
                                    spaceBefore=12, spaceAfter=10),
            "small": ParagraphStyle("ActSmall", fontName="ActRegular", fontSize=9, leading=12),
            "cell": ParagraphStyle("ActCell", fontName="ActRegular", fontSize=10, leading=13),
        }
        self.story = [
            self.paragraph("ИНСПЕКЦИЯ ГОСУДАРСТВЕННОГО СТРОИТЕЛЬНОГО НАДЗОРА ЛИПЕЦКОЙ ОБЛАСТИ", "head"),
            self.paragraph("Юридический адрес: ул. Доватора, д. 12Б, г. Липецк, 398024", "small"),
            Spacer(1, 7),
            self.paragraph("Черновик для сверки", "head"),
            self.paragraph(title, "title"),
        ]

    def paragraph(self, value, style="body"):
        scrubbed = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", str(value or EMPTY))
        return Paragraph(escape(scrubbed).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br/>"),
                         self.styles[style])

    def section(self, heading, value=""):
        self.story.extend((self.paragraph(heading, "section"), self.paragraph(value)))

    def field(self, label, value):
        self.story.append(self.paragraph(f"{label}: {value or EMPTY}"))

    def add_registry(self, number, link, date=""):
        if number:
            self.story.append(self.paragraph(f"Номер мероприятия в ЕРКНМ: {number}" + (f" от {date}" if date else "")))
        if link:
            self.story.append(Table([[qr_drawing(link), self.paragraph(
                "Карточка мероприятия в ЕРКНМ\n" + link, "small")]],
                colWidths=[88, self.doc.width - 88], style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        elif number:
            self.story.append(self.paragraph("Для QR-кода требуется идентификатор карточки ЕРКНМ.", "small"))

    def add_violations(self, violations, *, historical=False):
        if not violations:
            return
        label = "Нарушение" if historical else "Нарушенное требование и описание"
        rows = [[self.paragraph(text, "cell") for text in ("№", label, "Документ и пункт")]]
        for index, violation in enumerate(violations, 1):
            description = violation.text if historical else lines(
                violation.requirement.name if violation.requirement else "", violation.wording or violation.text,
            )
            document = lines(
                violation.normative_doc_text or (violation.normative_doc.code if violation.normative_doc else ""),
                violation.clause, violation.requirement.law if violation.requirement else "",
            )
            rows.append([
                self.paragraph(violation.seq_no if violation.seq_no is not None else index, "cell"),
                self.paragraph(description, "cell"),
                self.paragraph(document, "cell"),
            ])
        width = self.doc.width - 30
        self.story.append(LongTable(rows, colWidths=[30, width * .64, width * .36],
                                   repeatRows=1, splitInRow=1, style=TableStyle([
                                       ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                       ("GRID", (0, 0), (-1, -1), .45, colors.HexColor("#555555")),
                                       ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                                   ])))

    def build(self):
        def footer(canvas, document):
            canvas.saveState()
            canvas.setFont("ActRegular", 9)
            canvas.drawCentredString(A4[0] / 2, 24, f"Страница {document.page}")
            canvas.restoreState()

        self.doc.build(self.story, onFirstPage=footer, onLaterPages=footer)
        return self.output.getvalue()


def permit_details(obj):
    if not obj:
        return ""
    permits = sorted(obj.permits.all(), key=lambda permit: permit.seq, reverse=True)
    # Access выбирает последнее заполненное значение каждого реквизита отдельно.
    number = next((permit.number for permit in permits if permit.number), "")
    issued = next((permit.issue_date for permit in permits if permit.issue_date), None)
    valid = next((permit.extended_until or permit.valid_until for permit in permits
                  if permit.extended_until or permit.valid_until), None)
    return lines(
        f"Разрешение на строительство № {number}" if number else "",
        f"от {format_date(issued)}" if issued else "",
        f"Срок действия до {format_date(valid)}" if valid else "",
    )


def party_contract(inspection, party, organization):
    suffix = {"customer": "Зак", "contractor": "Под1", "contractor2": "Под2", "contractor3": "Под3"}.get(party.key)
    if not suffix or not organization:
        return ""
    function = {
        "технический заказчик": "технического заказчика",
        "строительный контроль": "строительного контроля",
        "подрядчик": "строительного подряда",
    }.get(legacy(inspection, "Деят" + suffix).casefold())
    if not function:
        return ""
    contract = legacy(inspection, "Договор" + suffix)
    return (f"{organization.short_name} осуществляет функцию {function} на основании договора "
            f"{contract or EMPTY}")


def render_act(inspection, party, violations, variant="act"):
    mandatory = variant == "mandatory"
    archived_form = variant == "legacy"
    documentary = variant == "act" and inspection.form == InspectionForm.DOCUMENTARY
    obj = inspection.object
    organization = getattr(obj, party.organization_field) if obj else None
    participants = list(inspection.participants.all())
    party_record = next((p for p in participants if p.seq == PARTY_SEQUENCES.get(party.key)), None)
    if party_record and party_record.organization:
        organization = party_record.organization
    number = str(inspection.number) if party.key == "developer" and inspection.number is not None else ""
    if party.key != "developer":
        number = (party_record.act_number if party_record else "") or legacy(inspection, party.act_number)
    decision = (inspection.order if party.key == "developer" else party_record.order if party_record else "")
    decision = decision or legacy(inspection, party.decision)
    decision_date = legacy_date(inspection, party.decision_date)
    registry_number = legacy(inspection, party.knm_number)
    link = registry_url(inspection, party, party_record)
    inspectors = inspector_names(inspection)
    representative = next((p for p in participants if p.seq == REPRESENTATIVE_SEQUENCES[party.key]), None)
    representative_name = ", ".join(filter(None, (representative.position, representative.full_name))) if representative else ""
    relevant = [v for v in violations if violation_group(v) in party.aliases and (
        v.text.strip() or (not archived_form and (v.wording.strip() or v.requirement_id))
    )]
    unresolved_count = sum(
        bool(v.text.strip() or v.wording.strip() or v.requirement_id)
        and not any(violation_group(v) in candidate.aliases for candidate in PARTIES)
        for v in violations
    )
    kind = " внеплановой" if documentary or inspection.kind == InspectionKind.UNSCHEDULED else ""
    if mandatory:
        title = "Акт обязательного профилактического визита"
    elif archived_form:
        title = "Акт проверки"
    else:
        title = f"Акт {FORMS[inspection.form]}{kind} проверки"
    heading = f"{title} № {number or '____'}".upper()
    pdf = PrintDocument(heading)
    paragraph, section, story = pdf.paragraph, pdf.section, pdf.story
    story.extend((
        paragraph(f"Место составления: {inspection.place or EMPTY}"),
        paragraph(f"Дата составления: {format_date((inspection.date_end or inspection.date_start) if archived_form else inspection.act_date, time=archived_form or mandatory) or EMPTY}"),
        paragraph(f"Номер дела: {(obj.case_number if obj else '') or EMPTY}      Экземпляр № ____"),
    ))
    if archived_form:
        section("Вид проверки и основание", lines(inspection.kind_raw, decision))
        section("Согласование с прокуратурой", legacy(inspection, "Прокурат"))
        section("Дата, время и продолжительность проверки", lines(
            duration(inspection),
            f"{inspection.time_spent} рабочих часов" if inspection.time_spent is not None else "",
        ))
        section("Лица, проводившие проверку", lines(*inspectors))
        section("Объект и контролируемое лицо", lines(
            obj.name if obj else "", obj.address if obj else "", inspection.work_type,
            party.label, (organization.full_name or organization.short_name) if organization else "",
        ))
        section("С копией приказа о проведении проверки ознакомлен(ы)", representative_name)
        section("При проведении проверки присутствовали", representative_name)
        section("Результаты проверки", lines(inspection.text, inspection.no_violations,
                                             inspection.unfulfilled_prescription, inspection.proposals))
        pdf.add_violations(relevant, historical=True)
        if unresolved_count:
            pdf.field("Нарушения без однозначного контролируемого лица", str(unresolved_count))
        section("Сведения о записи в журнале учёта проверок",
                f"Отметка о внесении записи {EMPTY}\n"
                f"Отметка об отсутствии журнала {EMPTY}\n"
                f"Подпись проверяющего {EMPTY}     Подпись представителя {EMPTY}")
        section("Прилагаемые к акту документы", legacy(inspection, "ПрилагДокум"))
        add_signatures(pdf, inspectors, representative_name)
        return pdf.build()
    pdf.add_registry(registry_number, link)
    basis = lines(inspection.mandatory_basis or legacy(inspection, "ОснованиеОбПрофВиз"),
                  inspection.mandatory_assignment or legacy(inspection, "НомерПроручОПФ")) if mandatory else decision
    section("1. Основание обязательного профилактического визита" if mandatory else "1. Решение о проведении проверки",
            lines(basis, f"Дата решения: {decision_date}" if decision_date and not mandatory else ""))
    section("2. Вид государственного надзора и предмет проверки",
            lines("Региональный государственный строительный надзор",
                  inspection.subject or legacy(inspection, "ПредметПроверки1"), inspection.work_type))
    section("3. Проверяющие", lines(*inspectors))
    section("4. Привлечённые специалисты, эксперты и участники",
            lines(*(f"{p.get_role_display()}: {', '.join(filter(None, (p.full_name, p.position)))}"
                    for p in participants if (p.full_name or p.position)
                    and (p == party_record or p == representative or p.role == ParticipantRole.OTHER))))
    section("5. Объект проверки", obj.name if obj else "")
    address = (inspection.documentary_address or legacy(inspection, "АдресДокумент")) if documentary else (obj.address if obj else "")
    section("6. Место проведения проверки", address)
    section("7. Контролируемое лицо", lines(
        party.label, organization.full_name or organization.short_name if organization else EMPTY,
        ", ".join(filter(None, (organization.postal_code, organization.postal_address))) if organization else "",
        f"ИНН {organization.inn}" if organization and organization.inn else "",
        f"Представитель: {representative_name}" if representative_name else "",
    ))
    interaction = (inspection.mandatory_interaction_duration if mandatory else "") or legacy(inspection, "СрокВзаимод")
    pause_reason = (inspection.mandatory_suspension_reason if mandatory else "") or legacy(inspection, "ПричинаПриост")
    pause_start = (format_date(inspection.mandatory_suspended_from, time=True) if mandatory else "") or legacy_date(inspection, "ДатаНачПриост", time=True)
    pause_end = (format_date(inspection.mandatory_suspended_until, time=True) if mandatory else "") or legacy_date(inspection, "ДатаОконПриост", time=True)
    section("8. Сроки обязательного профилактического визита" if mandatory else "8. Сроки проведения проверки", lines(
        duration(inspection),
        f"Продолжительность взаимодействия: {interaction}" if interaction else "",
        f"Причина приостановления: {pause_reason}" if pause_reason else "",
        f"Период приостановления: {pause_start or EMPTY} - {pause_end or EMPTY}" if pause_reason else "",
    ))
    section("9. Контрольные действия", control_actions(inspection, documentary))
    result_section = 11
    document_section = 10
    if documentary:
        section("10. Проверочные листы", "Проверочные листы не применялись.")
        document_section = 11
        result_section = 12
    if mandatory:
        # В R_001 раздел 10 оставлен для проверочных листов без привязанного поля.
        section("10. Проверочные листы")
    else:
        section(f"{document_section}. Рассмотренные документы и сведения", lines(*(
            value for value in (inspection.provided_documents,
                                *(legacy(inspection, k) for k in ("ИмеющДок", "ПредстДок", "МежведДок", "ИныеДок")))
        )))
    activity = "обязательного профилактического визита" if mandatory else "проверки"
    documentation = legacy(inspection, "ПредстИспДок").casefold() == "да"
    if mandatory and inspection.mandatory_documentation is not None:
        documentation = inspection.mandatory_documentation
    photography = inspection.mandatory_photography
    if photography is None:
        # Исторический R_001 содержал этот абзац без условия. Для новых
        # записей факт фотосъёмки должен быть явно указан человеком.
        photography = bool(inspection.legacy_source or inspection.legacy_extra)
    section(f"{result_section}. Результаты проверки", lines(
            f"В ходе {activity} представлена производственная и исполнительная документация "
            "по строительству (реконструкции) объекта капитального строительства."
            if (documentary or mandatory) and documentation else "",
            "Произведён осмотр объекта, в ходе которого велась фотосъёмка." if mandatory and photography else "",
            permit_details(obj) if documentary or mandatory else "",
            party_contract(inspection, party, organization) if mandatory else "",
            (inspection.mandatory_activity or legacy(inspection, "Деятельность")) if mandatory else "",
            inspection.result, inspection.works_on_day, inspection.text,
            inspection.no_violations, inspection.unfulfilled_prescription, inspection.proposals,
            legacy(inspection, "ФактУстрНаруш"), legacy(inspection, "ПричинаОтказа")))
    pdf.add_violations(relevant)
    if unresolved_count:
        story.append(paragraph(f"Нарушения без однозначного контролируемого лица требуют сверки: {unresolved_count}.",
                               "small"))
    section(f"{result_section + 1}. Приложения к акту",
            (inspection.mandatory_attachments if mandatory else "") or legacy(inspection, "ПрилагДокум"))
    add_signatures(pdf, inspectors, representative_name)
    if variant in ("act", "mandatory"):
        story.append(KeepTogether([
            paragraph("Порядок обжалования", "section"),
            paragraph(APPEAL_NOTICE),
            Paragraph(f'<link href="{APPEAL_URL}">{APPEAL_URL}</link>', pdf.styles["small"]),
            qr_drawing(APPEAL_URL, size=70),
        ]))
    return pdf.build()


def add_signatures(pdf, inspectors, representative_name):
    paragraph = pdf.paragraph
    pdf.story.append(KeepTogether([
        paragraph("Подписи должностных лиц", "section"),
        *(paragraph(f"{name}     {EMPTY}") for name in inspectors),
        paragraph("С актом ознакомлен(а), экземпляр акта получил(а)", "section"),
        paragraph(f"ФИО {representative_name or EMPTY}"),
        paragraph(f"Подпись {EMPTY}     Дата __________"),
        paragraph(f"Отметка об отказе от ознакомления: {EMPTY}"),
    ]))



def render_protocol(inspection):
    second = bool(legacy(inspection, "ДатаОкончОсмотр2"))
    number = inspection.protocol_number or legacy(inspection, "НомПротОсмотр2") or legacy(inspection, "НомПротОсмотр")
    start = "ДатНачОсмотр2" if second else "ДатНачОсмотр"
    end = "ДатаОкончОсмотр2" if second else "ДатОкончОсмотр"
    obj = inspection.object
    pdf = PrintDocument(f"ПРОТОКОЛ ОСМОТРА № {number or '____'}")
    pdf.field("Место составления", inspection.protocol_place or (inspection.district.name if inspection.district else inspection.place))
    pdf.field("Дата и время составления", format_date(inspection.protocol_date or inspection.observation_end, time=True)
              or legacy_date(inspection, end, time=True))
    pdf.field("Номер дела", obj.case_number if obj else "")
    inspectors = inspector_names(inspection)
    pdf.section("Должностные лица", lines(*inspectors))
    pdf.section("Объект и место осмотра", lines(obj.name, obj.address) if obj else "")
    pdf.section("Сроки осмотра", lines(
        f"Начало: {format_date(inspection.observation_start, time=True) or legacy_date(inspection, start, time=True) or EMPTY}",
        f"Окончание: {format_date(inspection.observation_end, time=True) or legacy_date(inspection, end, time=True) or EMPTY}",
    ))
    roles = {seq: party.label for party in PARTIES for seq in (REPRESENTATIVE_SEQUENCES[party.key],)}
    representatives = [(roles[p.seq], ", ".join(filter(None, (p.full_name, p.position))))
                       for p in inspection.participants.all() if p.seq in roles and (p.full_name or p.position)]
    pdf.section("В присутствии", lines(*(f"{role}: {name}" for role, name in representatives)))
    video = inspection.observation_video or legacy(inspection, "ВидеоОсмтр2") or legacy(inspection, "ВидеоОпрос")
    if video:
        pdf.field("Применение видеозаписи", video)
    pdf.section("В результате осмотра установлено", inspection.observation_result or inspection.text or legacy(inspection, "РезультатОсмотра"))
    pdf.section("Приложения к протоколу", inspection.observation_attachments or legacy(inspection, "ПрилОсмотр2") or legacy(inspection, "ПрилПротОпрос"))
    pdf.section("Подписи должностных лиц", lines(*(f"{name}  {EMPTY}" for name in inspectors)))
    pdf.section("С протоколом ознакомлен(а), экземпляр получил(а)",
                lines(*(f"{name}\nДата __________     Подпись {EMPTY}" for _, name in representatives)))
    return pdf.build()


def preventive_visit_place(measure):
    if measure.place:
        return measure.place
    onsite = measure.form.strip().casefold() == (
        "профилактическая беседа по месту осуществления деятельности контролируемого лица")
    return (measure.object.address if measure.object else "") if onsite else "г.Липецк, ул. Доватора, 12Б"


def render_preventive_visit(measure):
    pdf = PrintDocument(f"АКТ ПРОФИЛАКТИЧЕСКОГО ВИЗИТА № {measure.act_no or '____'}")
    pdf.field("Место составления", measure.act_place)
    pdf.field("Дата составления", format_date(measure.act_date))
    pdf.add_registry(measure.erknm_no, registry_link(measure.qr_code), format_date(measure.erknm_date))
    pdf.section("Решение о проведении профилактического визита", measure.decision)
    inspector = (lines(measure.inspector.full_name, measure.inspector.position) if measure.inspector else "")
    pdf.section("Должностное лицо", inspector)
    pdf.field("Вид мероприятия", measure.kind)
    pdf.field("Форма профилактического визита", measure.form)
    pdf.field("Дата проведения профилактического визита", format_date(measure.conducted_date))
    pdf.field("Место проведения профилактического визита", preventive_visit_place(measure))
    organization = measure.organization
    pdf.section("Контролируемое лицо", (organization.full_name or organization.short_name) if organization else "")
    if measure.object:
        pdf.field("Объект", measure.object.name)
    pdf.section("1. Контролируемое лицо проинформировано", measure.info)
    pdf.section("2. Контролируемое лицо проконсультировано по вопросам", measure.consultation)
    pdf.section("3. По результатам профилактического визита установлено", measure.result_text or measure.result)
    if measure.refusal:
        pdf.field("Отказ от профилактического визита", measure.refusal)
    pdf.section("Подпись должностного лица", lines(inspector, EMPTY))
    return pdf.build()
