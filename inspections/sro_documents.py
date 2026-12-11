from datetime import date

from django.core.exceptions import ObjectDoesNotExist
from django.utils import timezone
from django.utils.dateparse import parse_date

from core.models import Inspector
from .act_pdf import PARTIES, PrintDocument, format_date, legacy, lines, violation_group
from .controlled_parties import party_details


NUMBER_COLUMNS = {
    "developer": "НомУведСРО", "customer": "НомУведСРОЗак", "contractor": "НомУведСРОПод",
    "contractor2": "НомУведСРОПод2", "contractor3": "НомУведСРОПод3",
}


def notice_initial(check):
    initial = {f"{key}_number": legacy(check, column) for key, column in NUMBER_COLUMNS.items()}
    try:
        issued = parse_date(legacy(check, "ДатаУведСРО")[:10])
    except ValueError:
        issued = None
    name = legacy(check, "УведПодпис")
    matches = list(Inspector.objects.filter(short_name__iexact=name)[:2]) if name else []
    person = matches[0] if len(matches) == 1 else None
    return dict(initial, issued_on=issued,
                subject=legacy(check, "ПредметПровСРО") if check.legacy_source else check.subject,
                signatory=(person.name_with_initials or person.full_name) if person else name,
                position=person.position if person else "")


def notice_numbers(check):
    try:
        notice = check.sro_notice
    except ObjectDoesNotExist:
        return {key: legacy(check, column) for key, column in NUMBER_COLUMNS.items()}
    return {key: getattr(notice, f"{key}_number") for key in NUMBER_COLUMNS}


def notice_targets(check, issues):
    numbers = notice_numbers(check)
    if check.legacy_source and not hasattr(check, "sro_notice"):
        if (check.legacy_source != "main" or not check.object_id or check.legacy_code_offset
                or not check.date_start or timezone.localtime(check.date_start).date() < date(2010, 1, 1)):
            return
        violations = {violation_group(issue) for issue in issues}
        parties = ((party, getattr(check.object, party.organization_field)) for party in PARTIES
                   if violations.intersection(party.aliases))
    else:
        parties = ((party, org) for party, org, _, _ in party_details(check))
    for party, org in parties:
        number = numbers.get(party.key)
        if number and org and org.sro_name:
            yield party, org, number


def notice_datetime(value):
    local = timezone.localtime(value) if timezone.is_aware(value) else value
    return f"{local:%d.%m.%Y} {local.hour}:{local:%M:%S}"


def render_sro(check, organization, number, issued_on, subject, signatory, position):
    pdf = PrintDocument(f"Уведомление № {number}")
    pdf.story.append(pdf.paragraph("о проведении проверки индивидуального предпринимателя или юридического лица, "
                                   "являющегося членом саморегулируемой организации", "head"))
    if check.place:
        pdf.field("Место составления", check.place)
    pdf.field("Дата уведомления", format_date(issued_on))
    pdf.field("Настоящим уведомляется", ", ".join(filter(None, (organization.sro_name, organization.sro_email))))
    address = " ".join(filter(None, (organization.postal_code, organization.postal_address)))
    pdf.field("О проведении проверки в отношении", ", ".join(filter(None, (
        organization.full_name or organization.short_name, address, f"ИНН {organization.inn}" if organization.inn else "",
    ))))
    if check.object_id:
        pdf.field("Объект капитального строительства", check.object.name)
        pdf.field("Расположенного по адресу", check.object.address)
    if check.date_start and check.date_end:
        pdf.field("Срок проведения проверки", f"с {notice_datetime(check.date_start)} по {notice_datetime(check.date_end)}")
    pdf.field("Предмет проверки", subject)
    pdf.field("Подпись", lines(position, "__________________  " + signatory))
    primary = next(iter(check.inspector_links.all()), None)
    if primary:
        pdf.field("Исполнитель", lines(primary.inspector.full_name, primary.inspector.phone))
    return pdf.build()
