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
EMPTY = "____________________"
PARTY_SEQUENCES = {"customer": 10, "contractor": 11, "contractor2": 12, "contractor3": 13}


def violation_group(violation):
    return violation.violator.strip().casefold().replace(" ", "")


def party_options(inspection, violations):
    if inspection.form not in FORMS:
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
    if re.fullmatch(r"[0-9]{1,20}", code.strip()):
        return REGISTRY_URL + code.strip()
    qr = inspection.qr_code.strip()
    if party.key == "developer" and re.fullmatch(re.escape(REGISTRY_URL) + r"[0-9]{1,20}/?", qr):
        return qr
    return ""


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


def render_act(inspection, party, violations):
    register_fonts()
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, leftMargin=43, rightMargin=43, topMargin=39, bottomMargin=42,
                            title="Акт проверки", author="ГАСН")
    styles = {
        "body": ParagraphStyle("ActBody", fontName="ActRegular", fontSize=11, leading=15, spaceAfter=6),
        "section": ParagraphStyle("ActSection", fontName="ActBold", fontSize=11, leading=14,
                                  spaceBefore=8, spaceAfter=4, keepWithNext=True),
        "head": ParagraphStyle("ActHead", fontName="ActBold", fontSize=11, leading=14, alignment=TA_CENTER),
        "title": ParagraphStyle("ActTitle", fontName="ActBold", fontSize=15, leading=19, alignment=TA_CENTER,
                                spaceBefore=12, spaceAfter=10),
        "small": ParagraphStyle("ActSmall", fontName="ActRegular", fontSize=9, leading=12),
        "cell": ParagraphStyle("ActCell", fontName="ActRegular", fontSize=10, leading=13),
    }

    def paragraph(value, style="body"):
        scrubbed = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", str(value or EMPTY))
        return Paragraph(escape(scrubbed).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br/>"),
                         styles[style])

    def lines(*values):
        return "\n".join(str(value) for value in values if value)

    def section(heading, value=""):
        story.extend((paragraph(heading, "section"), paragraph(value)))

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
    links = list(inspection.inspector_links.select_related("inspector").order_by("seq", "pk"))
    inspectors = [", ".join(filter(None, (item.inspector.full_name, item.inspector.position))) for item in links]
    relevant = [v for v in violations if violation_group(v) in party.aliases]
    unresolved_count = sum(not any(violation_group(v) in candidate.aliases for candidate in PARTIES)
                           for v in violations)
    kind = " внеплановой" if inspection.kind == InspectionKind.UNSCHEDULED else ""
    heading = f"АКТ {FORMS[inspection.form]}{kind} проверки № {number or '____'}".upper()
    story = [
        paragraph("ИНСПЕКЦИЯ ГОСУДАРСТВЕННОГО СТРОИТЕЛЬНОГО НАДЗОРА ЛИПЕЦКОЙ ОБЛАСТИ", "head"),
        Spacer(1, 7),
        paragraph("Черновик для сверки", "head"),
        paragraph(heading, "title"),
        paragraph(f"Место составления: {inspection.place or EMPTY}"),
        paragraph(f"Дата составления: {format_date(inspection.act_date) or EMPTY}"),
        paragraph(f"Номер дела: {(obj.case_number if obj else '') or EMPTY}      Экземпляр № ____"),
    ]
    if registry_number:
        story.append(paragraph(f"Номер мероприятия в ЕРКНМ: {registry_number}"))
    if link:
        story.append(Table([[qr_drawing(link), paragraph("Карточка мероприятия в ЕРКНМ\n" + link, "small")]],
                           colWidths=[88, doc.width - 88], style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    section("1. Решение о проведении проверки", lines(decision, f"Дата решения: {decision_date}" if decision_date else ""))
    section("2. Вид государственного надзора и предмет проверки",
            lines("Региональный государственный строительный надзор", inspection.subject))
    section("3. Проверяющие", lines(*inspectors))
    section("4. Привлечённые специалисты, эксперты и участники",
            lines(*(f"{p.get_role_display()}: {', '.join(filter(None, (p.full_name, p.position)))}"
                    for p in participants if (p.full_name or p.position)
                    and (p == party_record or p.role in (ParticipantRole.OTHER, ParticipantRole.PRESENT)))))
    section("5. Объект проверки", obj.name if obj else "")
    address = legacy(inspection, "АдресДокумент") if inspection.form == InspectionForm.DOCUMENTARY else ""
    section("6. Место проведения проверки", address or (obj.address if obj else ""))
    section("7. Контролируемое лицо", lines(
        party.label, organization.full_name or organization.short_name if organization else EMPTY,
        f"ИНН {organization.inn}" if organization and organization.inn else "",
        organization.legal_address if organization else "",
    ))
    section("8. Сроки проведения проверки", lines(
        f"Начало: {format_date(inspection.date_start, time=True) or EMPTY}",
        f"Окончание: {format_date(inspection.date_end, time=True) or EMPTY}",
        f"Продолжительность взаимодействия: {legacy(inspection, 'СрокВзаимод')}" if legacy(inspection, "СрокВзаимод") else "",
        f"Причина приостановления: {legacy(inspection, 'ПричинаПриост')}" if legacy(inspection, "ПричинаПриост") else "",
        f"Период приостановления: {legacy_date(inspection, 'ДатаНачПриост', time=True) or EMPTY} - "
        f"{legacy_date(inspection, 'ДатаОконПриост', time=True) or EMPTY}" if legacy(inspection, "ПричинаПриост") else "",
    ))
    section("9. Контрольные действия", lines(*(
        legacy(inspection, k) for k in ("Осмотр", "РезультатОсмотра", "Досмотр", "РезДосмотр", "Опрос",
                                       "РезультОпрос", "ПолучПисьмОбъяс", "РезультатОбъясн", "ИстребДокум", "РезульИстреб")
    )))
    result_section = 11
    document_section = 10
    if inspection.form == InspectionForm.DOCUMENTARY:
        section("10. Сведения о проверочных листах")
        document_section = 11
        result_section = 12
    section(f"{document_section}. Рассмотренные документы и сведения", lines(*(
        legacy(inspection, k) for k in ("ИмеющДок", "ПредстДок", "МежведДок", "ИныеДок", "ПредстДокум")
    )))
    section(f"{result_section}. Результаты проверки", lines(inspection.result, inspection.works_on_day, inspection.text,
            inspection.no_violations, inspection.unfulfilled_prescription, inspection.proposals,
            legacy(inspection, "ФактУстрНаруш")))
    if relevant:
        table_rows = [[paragraph(label, "cell") for label in ("№", "Нарушенное требование и описание", "Документ и пункт")]]
        for index, v in enumerate(relevant, 1):
            table_rows.append([
                paragraph(v.seq_no if v.seq_no is not None else index, "cell"),
                paragraph(lines(v.requirement.name if v.requirement else "", v.wording or v.text), "cell"),
                paragraph(lines(v.normative_doc_text or (v.normative_doc.code if v.normative_doc else ""),
                                v.clause, v.requirement.law if v.requirement else ""), "cell"),
            ])
        story.append(LongTable(table_rows, colWidths=[30, (doc.width - 30) * .64, (doc.width - 30) * .36],
                               repeatRows=1, splitInRow=1, style=TableStyle([
                                   ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                   ("GRID", (0, 0), (-1, -1), .45, colors.HexColor("#555555")),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                               ])))
    if unresolved_count:
        story.append(paragraph(f"Нарушения без однозначного контролируемого лица требуют сверки: {unresolved_count}.",
                               "small"))
    section(f"{result_section + 1}. Приложения к акту", legacy(inspection, "ПрилагДокум"))
    story.append(KeepTogether([
        paragraph("Подписи должностных лиц", "section"),
        *(paragraph(f"{item.inspector.full_name}     {EMPTY}") for item in links),
        paragraph("С актом ознакомлен(а), экземпляр акта получил(а)", "section"),
        paragraph(f"ФИО {EMPTY}     Подпись {EMPTY}     Дата __________"),
        paragraph(f"Отметка об отказе от ознакомления: {EMPTY}"),
    ]))

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont("ActRegular", 9)
        canvas.drawCentredString(A4[0] / 2, 24, f"Страница {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()
