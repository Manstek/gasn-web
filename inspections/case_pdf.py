"""Документы дела: протоколы R_284/R_154 и предписания R_152/R_263."""
from datetime import datetime
from pathlib import Path

from reportlab.lib import colors
from reportlab.platypus import Image, KeepTogether, LongTable

from .act_pdf import (EMPTY, PARTIES, PARTY_SEQUENCES, REPRESENTATIVE_SEQUENCES, PrintDocument, format_date, legacy, lines,
                      party_contract, permit_details)


CASE_PRINT_FORMS = {
    "protocol": "Протокол об административном правонарушении",
    "prescription": "Предписание об устранении нарушений",
    "protocol-legacy": "Протокол (старый бланк)",
    "prescription-legacy": "Предписание (старый бланк)",
    "resolution": "Реквизиты постановления",
}
CASE_PRINT_PERMISSIONS = {
    "protocol": ("admincase", "inspection", "violation"),
    "prescription": ("admincase", "inspection", "violation"),
    "protocol-legacy": ("admincase", "inspection", "violation"),
    "prescription-legacy": ("admincase", "inspection", "violation"),
    "resolution": ("admincase",),
}
PRESCRIPTION_RESTRICTION = (
    "Согласно ч. 6 ст. 52 Градостроительного кодекса РФ и ч. 3 ст. 9.5 КоАП РФ "
    "продолжение работ до составления актов об устранении выявленных инспекцией Госстройнадзора Липецкой "
    "области недостатков (нарушений) не допускается."
)


def can_print_case(user, variant):
    return variant in CASE_PRINT_PERMISSIONS and all(
        user.has_perm(f"inspections.view_{name}") or user.has_perm(f"inspections.change_{name}")
        for name in CASE_PRINT_PERMISSIONS[variant])


def source_text(case, key, fallback=""):
    """Реквизиты самого дела не заменяются актуальной карточкой объекта."""
    return legacy(case, key) if case.legacy_source else fallback


def case_check_date(case):
    try:
        value = datetime.fromisoformat(legacy(case, "ДатаПроверки"))
        return value if 1980 <= value.year <= 2040 else None
    except ValueError:
        return None


def timestamp(value):
    return format_date(value, time=True) + value.strftime(":%S") if value else ""


def protocol_date(case):
    value = format_date(case.protocol_date)
    if case.protocol_time and case.protocol_date:
        return value + case.protocol_time.strftime(" %H:%M:%S")
    try:
        raw = datetime.fromisoformat(legacy(case, "ДатПроток"))
        if raw.date() == case.protocol_date:
            value += raw.strftime(" %H:%M:%S")
    except ValueError:
        pass
    return value


def case_party(case):
    if case.respondent_role:
        return next((party for party in PARTIES if party.key == case.respondent_role), None)
    code = legacy(case, "ВидН").casefold()
    key = {"застр": "developer", "зак": "customer", "под": "contractor",
           "под2": "contractor2", "под3": "contractor3"}.get(code)
    return next((party for party in PARTIES if party.key == key), None)


def case_participant(case, slots):
    party = case_party(case)
    if not case.inspection_id or not party or party.key not in slots:
        return None
    return case.inspection.participants.filter(seq=slots[party.key]).first()


def case_organization(case):
    """Справочник используется только для нового дела того же юридического лица."""
    if case.legacy_source or case.person_type != "Ю" or not case.inspection_id:
        return None
    participant = case_participant(case, PARTY_SEQUENCES)
    party = case_party(case)
    obj = case.inspection.object
    org = participant.organization if participant and participant.organization_id else (
        getattr(obj, party.organization_field) if obj and party else None)
    if org and case.legal_entity.strip().casefold() in {
            name.strip().casefold() for name in (org.short_name, org.full_name) if name.strip()}:
        return org
    return None


def case_representative(case):
    representative = case_participant(case, REPRESENTATIVE_SEQUENCES) if not case.legacy_source else None
    return source_text(case, "ОтвПредставит", lines(representative.position, representative.full_name)
                       if representative else "")


def object_work_type(obj):
    return (obj.get_work_type_display() or obj.work_type_raw) if obj else ""


def case_violations(case, *, prescription=False):
    from .koap import article_key
    if not case.inspection_id:
        return []
    role = legacy(case, "ВидН").casefold()
    # У дела нет отдельного FK на нарушителя. Не подмешиваем нарушения других лиц.
    party = case_party(case)
    if not role and not party:
        return []
    if not prescription and not case.article_koap.strip():
        return []
    rows = case.inspection.violations.select_related("requirement", "normative_doc").order_by("seq_no", "pk")
    result = []
    for row in rows:
        roles = party.aliases if case.respondent_role and party else (role,)
        if row.violator.strip().casefold() not in roles:
            continue
        if prescription:
            if row.legacy_source:
                if row.legacy_extra.get("Меры") is None:
                    continue
            elif not row.measures.strip():
                continue
        elif article_key(row.article_koap) != article_key(case.article_koap):
            continue
        result.append(row)
    return result


def case_print_options(case):
    available = {
        "protocol": bool(case.protocol_no or case.protocol_date),
        "prescription": bool(case.prescription_no or case.prescription_date) and bool(
            case_violations(case, prescription=True)),
        "resolution": bool(case.resolution_no or case.resolution_date),
    }
    available["protocol-legacy"] = available["protocol"]
    available["prescription-legacy"] = available["prescription"]
    return [(key, label) for key, label in CASE_PRINT_FORMS.items() if available[key]]


def decision_details(case):
    act, party = case.inspection, case_party(case)
    if not act or not party:
        return "", ""
    participant = case_participant(case, PARTY_SEQUENCES)
    decision = act.order if party.key == "developer" else legacy(act, party.decision)
    if not decision:
        registry_key = {"developer": "НомПровЗастр", "customer": "НомПровЗак", "contractor": "НомПровПод",
                        "contractor2": "НомПровПод1", "contractor3": "НомПровПод2"}[party.key]
        decision = legacy(act, registry_key)
        try:
            when = datetime.fromisoformat(legacy(act, party.decision_date))
            if decision:
                decision += " от " + format_date(when)
        except ValueError:
            pass
    number = str(act.number) if party.key == "developer" and act.number is not None else (
        legacy(act, party.act_number) if party.key != "developer" else "")
    if participant and not case.legacy_source:
        decision = participant.order or decision
        number = participant.act_number or number
    return decision, number


def order_reference(value):
    return value if value.lstrip().startswith("№") else "№ " + (value or EMPTY)


def violation_description(row, *, prescription=False):
    if not row.legacy_source and row.requirement:
        return lines(row.requirement.name, row.wording or row.text)
    if prescription:
        if not row.legacy_source:
            return lines(row.requirement.name if row.requirement else "", row.text, row.wording)
        return lines(row.requirement.name if row.requirement else "", row.wording)
    return lines(" ".join(filter(None, (row.place, row.text))) or (
        row.requirement.name if row.requirement else ""), row.wording)


def violation_document(row, *, prescription=False):
    if prescription and row.legacy_source:
        return row.requirement.law if row.requirement else ""
    if row.legacy_source:
        return " ".join(filter(None, (row.tech_regulation_ref, legacy(row, "НаимНормДок"),
                                      legacy(row, "НормДок"), row.clause))) or (
            row.requirement.law if row.requirement else "")
    return lines(row.tech_regulation_ref, row.normative_doc_text or (
        row.normative_doc.full_name or row.normative_doc.short_name if row.normative_doc else ""), row.clause,
        row.requirement.law if row.requirement else "")


def add_violation_table(pdf, rows, *, prescription=False, compact=False):
    labels = ["№ п/п", "Наименование обязательного требования, которое нарушено", "Документ"]
    weights = [6, 60, 34]
    if prescription:
        labels = ["№ п/п", "Описание, характер, конкретный вид нарушений", "Ссылки на требования",
                  "Предписываемые меры по устранению выявленного нарушения", "Срок выполнения до"]
        weights = [6, 32, 20, 28, 14]
    if compact:
        labels = ["Пункт акта", "Меры по устранению нарушения", "Срок выполнения до"]
        weights = [12, 68, 20]
    cells = [[pdf.paragraph(label, "cell") for label in labels]]
    point_sum = None
    for index, row in enumerate(rows, 1):
        values = [str(index), violation_description(row, prescription=prescription),
                  violation_document(row, prescription=prescription)]
        if prescription:
            values += [legacy(row, "Меры") if row.legacy_source else row.measures, format_date(row.deadline)]
        if compact:
            # R_263: ControlSource=НомПП, RunningSum=2 (1, 2 -> 1, 3).
            if row.seq_no is not None:
                point_sum = (point_sum or 0) + row.seq_no
            values = [str(point_sum) if point_sum is not None else "", values[-2], values[-1]]
        cells.append([pdf.paragraph(value, "cell") for value in values])
    if len(cells) == 1:
        cells.append([pdf.paragraph(EMPTY, "cell") for _ in labels])
    pdf.story.append(LongTable(cells, colWidths=[pdf.doc.width * weight / sum(weights) for weight in weights],
        repeatRows=1, splitInRow=1, style=[("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), .4, colors.HexColor("#555555")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee"))]))


def document_header(pdf, *, emblem=True):
    pdf.styles["body"].fontSize = 10.5
    pdf.styles["body"].leading = 13
    pdf.styles["body"].spaceAfter = 4
    pdf.styles["cell"].fontSize = 9
    pdf.styles["cell"].leading = 11
    pdf.styles["title"].fontSize = 13
    pdf.styles["title"].leading = 16
    pdf.story.insert(2, pdf.paragraph("Телефон/факс: 8 (4742) 40-95-96 · E-mail: gasn@admlr.lipetsk.ru", "small"))
    # Тот же JPEG из Word/OLE-заголовка R_152 и R_284; без исполняемого OLE-контейнера.
    if emblem:
        pdf.story.insert(0, Image(str(Path(__file__).with_name("assets") / "lipetsk_legacy_emblem.jpg"),
                                  width=57 * 131 / 213, height=57, hAlign="CENTER"))


def render_case_protocol(case, *, old_form=False):
    pdf = PrintDocument(f"ПРОТОКОЛ № {case.protocol_no or '____'}\nоб административном правонарушении")
    document_header(pdf)
    act, inspector = case.inspection, case.inspector
    obj = act.object if act else None
    org = case_organization(case)
    pdf.field("Дата составления", protocol_date(case))
    pdf.field("Место составления", source_text(case, "МестоСоставления", act.place if act else ""))
    officer = lines(inspector.position_dative, inspector.name_dative) if inspector else ""
    pdf.story.append(pdf.paragraph(f"Мною, {officer or EMPTY}, руководствуясь статьями 28.2, 28.3 "
                                  "Кодекса Российской Федерации об административных правонарушениях"))
    kinds = {"Ю": "юридического лица", "Д": "должностного лица", "Ф": "физического лица",
             "ИП": "индивидуального предпринимателя"}
    pdf.field("В отношении", lines(kinds.get(case.person_type, case.person_type), case.legal_entity))
    address_label = "Расположенного по адресу" if case.person_type == "Ю" else "Проживающего по адресу"
    pdf.field(address_label, source_text(case, "АдресОрг", org.legal_address if org else ""))
    pdf.field("Реквизиты", source_text(case, "Реквизиты", lines(
        "ИНН " + org.inn if org and org.inn else "", "ОГРН " + org.ogrn if org and org.ogrn else "",
        org.bank_details if org else "")))
    pdf.field("Должностное лицо", " ".join(filter(None, (legacy(case, "Должн"), case.official))))
    pdf.field("Контактный телефон", legacy(case, "Телеф"))
    if legacy(case, "ДругиеДанные"):
        pdf.story.append(pdf.paragraph(legacy(case, "ДругиеДанные") + " составлен настоящий протокол."))
    pdf.field("Начало проверки", timestamp(act.date_start if act and act.date_start else case_check_date(case)))
    if act:
        pdf.field("Окончание проверки", timestamp(act.date_end))
    pdf.story.append(pdf.paragraph("В ходе проведения инспекционной проверки" if act and act.date_start else "Установлено, что"))
    work = source_text(case, "ВидРаб", object_work_type(obj)).casefold()
    action = {"строительство": "строительстве", "реконструкция": "реконструкции",
              "капитальный ремонт": "капитальном ремонте"}.get(work, "____________________")
    if case.legacy_source:
        action = "строительстве" if work == "строительство" else "реконструкции"
    pdf.field(f"При {action} объекта капитального строительства", source_text(case, "Объект", obj.name if obj else ""))
    pdf.field("Адрес объекта", source_text(case, "АдресОбъекта", obj.address if obj else ""))
    decision, _ = decision_details(case)
    pdf.story.append(pdf.paragraph("На основании приказа " + order_reference(decision)))
    if obj and not old_form:
        pdf.story.append(pdf.paragraph(permit_details(obj)))
    if not old_form and act and legacy(act, "ПредстИспДок").casefold() == "да":
        pdf.story.append(pdf.paragraph("Рассмотрев представленную исполнительную и производственную документацию "
            "по строительству (реконструкции) объекта капитального строительства, установлен факт события "
            "административного правонарушения."))
    else:
        pdf.story.append(pdf.paragraph("Установлен факт события административного правонарушения."))
    party = case_party(case)
    if not old_form and act and obj and party:
        contract = party_contract(act, party, getattr(obj, party.organization_field))
        if contract:
            pdf.story.append(pdf.paragraph(contract))
    if not old_form and act and legacy(act, "Деятельность"):
        pdf.story.append(pdf.paragraph(legacy(act, "Деятельность")))
    pdf.story.append(pdf.paragraph("В результате проверки установлено(ы) нарушение(я):", "section"))
    add_violation_table(pdf, case_violations(case))
    if old_form:
        pdf.story.append(pdf.paragraph(f"В соответствии с {case.article_koap or EMPTY} Кодекса РФ об административных "
            f"правонарушениях, за {case.facts or EMPTY} предусматривается административное наказание — "
            f"{legacy(case, 'ВСоотвСКодексом') or EMPTY}"))
    else:
        pdf.story.append(pdf.paragraph("В чем усматриваются признаки состава административного правонарушения, "
            f"предусмотренного {case.article_koap or EMPTY} Кодекса Российской Федерации об административных правонарушениях."))
    representative = case_representative(case)
    explanation = "Объяснения физического лица или законного представителя юридического лица, в отношении которого " \
                  "возбуждено дело, иные сведения, необходимые для разрешения дела"
    if not old_form:
        pdf.section(explanation, "\n".join([EMPTY] * 2))
    pdf.story.append(pdf.paragraph("Права и обязанности, предусмотренные статьями 24.2, 25.1 Кодекса РФ об "
        "административных правонарушениях, мне разъяснены и понятны. Я имею право: знакомиться с материалами дела, "
        "представлять доказательства, присутствовать при рассмотрении дела, выступать, давать объяснения, заявлять "
        "ходатайства и отводы, приносить жалобы на родном языке, пользоваться услугами переводчика, юридической "
        "помощью защитника, а также иными процессуальными правами в соответствии с настоящим Кодексом РФ."))
    pdf.field("Подпись", lines(EMPTY, representative))
    if old_form:
        pdf.section(explanation, "\n".join([EMPTY] * 2))
    pdf.field("С протоколом ознакомлен, копия протокола вручена (не вручена)", representative)
    pdf.field("Подпись", EMPTY)
    pdf.section("Объяснения и замечания по содержанию протокола", "Отсутствуют / прилагаются к протоколу " + EMPTY)
    pdf.field("Подпись должностного лица, составившего протокол", lines(
        (inspector.name_with_initials or inspector.full_name) if inspector else legacy(case, "Исполнит"), EMPTY))
    absence_values = ("Должн", "ДолжЛицо", "НомДатаИзвещПротокол")
    if (case.legacy_source and case.legacy_extra.get("ОтвПредставит") is None
            and all(case.legacy_extra.get(key) is not None for key in absence_values)):
        person = " ".join(filter(None, (legacy(case, "Должн"), case.official)))
        pdf.story.append(pdf.paragraph(f"Для составления протокола об административном правонарушении {person or EMPTY} "
            "не явился, о времени и месте составления протокола извещен надлежащим образом "
            f"({legacy(case, 'НомДатаИзвещПротокол') or EMPTY}), протокол составлен в его отсутствие."))
    return pdf.build()


def render_case_prescription(case, *, old_form=False):
    rows = case_violations(case, prescription=True)
    if not rows:
        raise ValueError("У дела нет нарушений с предписываемыми мерами")
    act, inspector = case.inspection, case.inspector
    obj = act.object if act else None
    work = ((obj.work_type_raw if obj else "") if case.legacy_source else object_work_type(obj)).strip().casefold()
    kind = {"строительство": "СТРОИТЕЛЬСТВЕ", "реконструкция": "РЕКОНСТРУКЦИИ",
            "капитальный ремонт": "КАПИТАЛЬНОМ РЕМОНТЕ"}.get(work, "КАПИТАЛЬНОМ РЕМОНТЕ" if case.legacy_source else EMPTY)
    title = f"ПРЕДПИСАНИЕ № {case.prescription_no or '____'}\nОБ УСТРАНЕНИИ НАРУШЕНИЙ ПРИ {kind} ОБЪЕКТА КАПИТАЛЬНОГО СТРОИТЕЛЬСТВА"
    pdf = PrintDocument(title)
    document_header(pdf, emblem=not old_form)
    pdf.field("Номер дела", obj.case_number if obj else "")
    pdf.field("Экземпляр №", EMPTY)
    pdf.field("Дата", format_date(case.prescription_date))
    pdf.field("Место составления", source_text(case, "Район" if old_form else "МестоСоставления", act.place if act else ""))
    recipient = source_text(case, "ЮрЛицоДатПод", case.legal_entity)
    pdf.field("Выдано", recipient)
    org = case_organization(case)
    pdf.field("Адрес организации", source_text(case, "АдресОрг", org.legal_address if org else ""))
    pdf.field("Объект капитального строительства", source_text(case, "Объект", obj.name if obj else ""))
    pdf.field("Адрес объекта", source_text(case, "АдресОбъекта", obj.address if obj else ""))
    pdf.field("На день проверки производились работы", legacy(case, "РаботыНаМомент"))
    decision, number = decision_details(case)
    fallback_date = case_check_date(case) if case.legacy_source else (act.date_start if act else None)
    when = format_date(act.date_end if act and act.date_end else fallback_date)
    if old_form:
        work = source_text(case, "ВидРаб", object_work_type(obj)).casefold()
        pdf.field("В отношении", {"строительство": "строительства", "реконструкция": "реконструкции"}.get(
            work, "капитального ремонта" if case.legacy_source or work == "капитальный ремонт" else EMPTY))
        pdf.story.append(pdf.paragraph(f"По результатам проведенной проверки составлен акт № {number or EMPTY} "
            f"от {when or EMPTY}, на основании которого предписываю:"))
    else:
        pdf.story.append(pdf.paragraph(f"По результатам проведенной проверки на основании приказа {order_reference(decision)} "
            f"составлен акт № {number or EMPTY} от {when or EMPTY} и установлено, что юридическим лицом "
            "(индивидуальным предпринимателем):"))
        pdf.story.append(pdf.paragraph(recipient))
        pdf.field("ИНН", source_text(case, "ИНН", org.inn if org else ""))
        pdf.story.append(pdf.paragraph("допущены и предписываются к устранению следующие нарушения:", "section"))
    add_violation_table(pdf, rows, prescription=True, compact=old_form)
    if old_form:
        pdf.story.append(pdf.paragraph(PRESCRIPTION_RESTRICTION))
    pdf.story.append(pdf.paragraph("За неисполнение или ненадлежащее исполнение в срок настоящего предписания "
        "застройщик или заказчик либо лицо, осуществляющее строительство, несет административную ответственность, "
        "предусмотренную частью 6 статьи 19.5 Кодекса Российской Федерации об административных правонарушениях."))
    if not old_form:
        pdf.story.append(pdf.paragraph(PRESCRIPTION_RESTRICTION))
    pdf.story.append(pdf.paragraph(f"О выполнении настоящего предписания в срок до "
        f"{format_date(case.prescription_deadline) or EMPTY} уведомить Инспекцию государственного строительного "
        "надзора Липецкой области, расположенную по адресу: 398024, г. Липецк, ул. Доватора, 12-б."))
    signatures = [pdf.paragraph("Лицо, выдавшее предписание:", "section"), pdf.paragraph(lines(
        inspector.position if inspector else "", legacy(case, "Исполнит") or (inspector.full_name if inspector else ""), EMPTY))]
    if act and not old_form:
        second = next((link.inspector for link in act.inspector_links.select_related("inspector").all()
                       if link.seq == 2), None)
        if second:
            signatures.append(pdf.paragraph(lines(second.position, second.full_name, EMPTY)))
    signatures += [pdf.paragraph("Экземпляр предписания получил:", "section"),
        pdf.paragraph(lines(legacy(case, "ДолжОтвПредст"), case_representative(case), EMPTY)),
        pdf.paragraph("Реквизиты документа о представительстве: " + EMPTY),
        pdf.paragraph('«____» __________ _____ г.     Подпись ' + EMPTY)]
    pdf.story.append(KeepTogether(signatures))
    return pdf.build()


def render_resolution_record(case):
    pdf = PrintDocument(f"РЕКВИЗИТЫ ПОСТАНОВЛЕНИЯ № {case.resolution_no or '____'}")
    pdf.story.append(pdf.paragraph("Печатная карточка реквизитов. Бланк постановления в исходном Access "
        "не обнаружен; текст самого постановления не воспроизведён.", "small"))
    for label, value in [("Номер постановления", case.resolution_no), ("Дата постановления", format_date(case.resolution_date)),
        ("Лицо", case.legal_entity), ("Должностное лицо", case.official), ("Статья КоАП", case.article_koap),
        ("Протокол", case.protocol_no), ("Дата протокола", protocol_date(case)),
        ("Наказание", case.get_punishment_display() or case.punishment_raw),
        ("Штраф, ₽", f"{case.fine:.2f}" if case.fine is not None else ""),
        ("Инспектор", case.inspector.full_name if case.inspector else legacy(case, "Исполнит"))]:
        pdf.field(label, value)
    if case.punishment_raw and case.punishment_raw != case.get_punishment_display():
        pdf.field("Исходный вид наказания", case.punishment_raw)
    pdf.section("Факты нарушения", case.facts)
    return pdf.build()


def render_case_document(case, variant):
    if variant not in dict(case_print_options(case)):
        raise ValueError("Документ отсутствует у выбранного дела")
    if variant == "protocol-legacy":
        return render_case_protocol(case, old_form=True)
    if variant == "prescription-legacy":
        return render_case_prescription(case, old_form=True)
    return {"protocol": render_case_protocol, "prescription": render_case_prescription,
            "resolution": render_resolution_record}[variant](case)
