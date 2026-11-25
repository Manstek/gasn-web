"""Исходящее письмо по полям R_141, с реквизитами из карточки письма."""
from pathlib import Path

from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image, KeepTogether, Spacer, Table

from inspections.act_pdf import EMPTY, PrintDocument, format_date, lines


def postal_address(letter):
    street = " ".join(value.strip() for value in (letter.street_type, letter.street) if value.strip())
    if letter.house.strip():
        street += (", " if street else "") + "д. " + letter.house.strip()
    if letter.apartment.strip():
        street += (", " if street else "") + "кв. " + letter.apartment.strip()
    district = letter.district.name if letter.district_id else letter.district_raw
    return lines(street, letter.locality, ", ".join(filter(None, (district, letter.postal_code))))


def reply_reference(letter):
    # Только сохранённые реквизиты исходящего: печать не раскрывает связанное входящее.
    return letter.reply_note.strip() or letter.reply_reference.strip()


def render_outgoing_letter(letter):
    pdf = PrintDocument(f"Исходящее письмо № {letter.number}")
    pdf.styles["body"].fontSize = 12
    pdf.styles["body"].leading = 16
    pdf.styles["body"].spaceAfter = 8
    pdf.styles["letterhead"] = ParagraphStyle("LetterHead", parent=pdf.styles["head"], fontSize=10, leading=12)
    pdf.styles["greeting"] = ParagraphStyle("LetterGreeting", parent=pdf.styles["body"], alignment=TA_CENTER)
    pdf.styles["subject"] = ParagraphStyle("LetterSubject", parent=pdf.styles["body"], fontName="ActBold", spaceBefore=12)
    # Шапка согласована с остальными PDF проекта. Старые адрес и телефон из OLE R_141 не переносятся.
    heading, address = pdf.story[:2]
    heading = pdf.paragraph(heading.getPlainText(), "letterhead")
    emblem = Image(str(Path(__file__).resolve().parent.parent / "inspections" / "assets" /
                       "lipetsk_legacy_emblem.jpg"), width=31, height=50, hAlign="CENTER")
    head = [Table([[emblem]], colWidths=[pdf.doc.width * .46],
                  style=[("ALIGN", (0, 0), (-1, -1), "CENTER"),
                         ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]),
            Spacer(1, 7), heading, address]
    recipients = []
    for index, (position, name) in enumerate(((letter.addressee_position, letter.addressee),
                                             (letter.second_addressee_position, letter.second_addressee))):
        if position.strip() or name.strip():
            recipients += [pdf.paragraph(lines(position, name)), Spacer(1, 7)]
        if index == 0 and postal_address(letter):
            recipients += [pdf.paragraph(postal_address(letter)), Spacer(1, 7)]
    if not recipients:
        recipients = [pdf.paragraph("Адресат: " + EMPTY)]
    pdf.story = [pdf.paragraph("Черновик для сверки", "small"), Spacer(1, 10),
        Table([[head, recipients]], colWidths=[pdf.doc.width * .46, pdf.doc.width * .54], splitInRow=1,
              style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0),
                     ("LEFTPADDING", (1, 0), (1, 0), 22), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]),
        Spacer(1, 15), pdf.paragraph(f"{format_date(letter.date) or EMPTY}    № {letter.number or EMPTY}")]
    reference = reply_reference(letter)
    if reference:
        # Не дублируем «На №», когда отметка уже содержит вводные слова.
        prefix = "" if reference.casefold().startswith(("на ", "ответ ")) else "На № "
        pdf.story.append(pdf.paragraph(prefix + reference))
    if letter.subject.strip():
        pdf.story.append(pdf.paragraph(letter.subject, "subject"))
    if letter.greeting.strip():
        pdf.story.append(pdf.paragraph(letter.greeting, "greeting"))
    pdf.story.append(pdf.paragraph(letter.text))
    if letter.attachments.strip():
        pdf.story.append(pdf.paragraph(letter.attachments))
    # Не подставляем зашитую в Access подпись А.И. Пузикова вместо подписанта письма.
    signature = [Spacer(1, 18), pdf.paragraph(lines("Подпись: " + EMPTY, letter.signed_by))]
    if letter.executor_id:
        signature += [Spacer(1, 12), pdf.paragraph(lines("Исполнитель: " + letter.executor.full_name,
                                                       letter.executor.phone), "small")]
    pdf.story.append(KeepTogether(signature))
    return pdf.build()
