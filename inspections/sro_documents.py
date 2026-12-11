from django.core.exceptions import ObjectDoesNotExist
from django.utils.dateparse import parse_date

from core.models import Inspector
from .act_pdf import PrintDocument, format_date, legacy, lines, violation_group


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
    return dict(initial, issued_on=issued, subject=legacy(check, "ПредметПровСРО") or check.subject,
                signatory=person.full_name if person else name,
                position=(person.position_full or person.position) if person else "")


def notice_numbers(check):
    try:
        notice = check.sro_notice
    except ObjectDoesNotExist:
        return {key: legacy(check, column) for key, column in NUMBER_COLUMNS.items()}
    return {key: getattr(notice, f"{key}_number") for key in NUMBER_COLUMNS}


def render_sro(check, party, organization, number, issued_on, subject, signatory, position, issues):
    pdf = PrintDocument("Уведомление СРО о проверке")
    pdf.field("Исходящий номер", number)
    pdf.field("Дата уведомления", format_date(issued_on))
    pdf.field("Саморегулируемая организация", organization.sro_name)
    pdf.field("Электронная почта СРО", organization.sro_email)
    pdf.field(party.label, organization.full_name or organization.short_name)
    pdf.field("ИНН / ОГРН", lines(organization.inn, organization.ogrn))
    pdf.field("Почтовый адрес", " ".join(filter(None, (organization.postal_code, organization.postal_address))))
    if check.object_id:
        pdf.field("Объект", check.object.name)
        pdf.field("Адрес", check.object.address)
    pdf.field("Период проверки", " — ".join(filter(None, (format_date(check.date_start), format_date(check.date_end)))))
    pdf.field("Предмет проверки", subject)
    pdf.add_violations([issue for issue in issues if violation_group(issue) in party.aliases])
    pdf.field("Подпись", lines(position, signatory))
    primary = next(iter(check.inspector_links.all()), None)
    if primary:
        pdf.field("Исполнитель", lines(primary.inspector.full_name, primary.inspector.phone))
    return pdf.build()
