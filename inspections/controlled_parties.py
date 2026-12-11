from .act_pdf import PARTIES, PARTY_SEQUENCES, REPRESENTATIVE_SEQUENCES, legacy


MSP_COLUMNS = {
    "developer": "МСПЗастр", "customer": "МСПЗак", "contractor": "МСППод1",
    "contractor2": "МСППод2", "contractor3": "МСППод3",
}


def party_details(check):
    slots = {row.seq: row for row in check.participants.all()}
    for party in PARTIES:
        participant = slots.get(PARTY_SEQUENCES.get(party.key))
        representative = slots.get(REPRESENTATIVE_SEQUENCES[party.key])
        organization = next((row.organization for row in (participant, representative)
                             if row and row.organization_id), None)
        if organization is None and check.object_id:
            organization = getattr(check.object, party.organization_field)
        yield party, organization, participant, representative


def msp_status(value):
    if str(value).strip().casefold() in {"да", "1", "true", "-1"}:
        return "Да"
    if str(value).strip().casefold() in {"нет", "0", "false"}:
        return "Нет"
    return ""


def controlled_measures(check):
    for party, org, participant, representative in party_details(check):
        explicit = any(row.erknm_code for row in (participant, representative) if row)
        if party.key == "developer":
            explicit = explicit or bool(check.erknm_code)
        if check.legacy_source:
            knm = bool(legacy(check, party.qr_code)) or explicit
            number = legacy(check, party.knm_number)
            msp = bool(number and number != "0" and msp_status(legacy(check, MSP_COLUMNS[party.key])) == "Да")
        else:
            knm = explicit
            msp = knm and org is not None and msp_status(org.msp_status) == "Да"
        yield knm, msp
