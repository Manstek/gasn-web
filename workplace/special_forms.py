from inspections.models import Inspection
from .forms import WorkForm


PROTOCOL_FIELDS = ("protocol_number", "protocol_place", "protocol_date", "observation_start", "observation_end",
                   "observation_result", "observation_video", "observation_attachments")
MANDATORY_FIELDS = ("mandatory_basis", "mandatory_assignment", "mandatory_activity", "mandatory_documentation",
                    "mandatory_photography", "mandatory_interaction_duration", "mandatory_suspension_reason",
                    "mandatory_suspended_from", "mandatory_suspended_until", "mandatory_attachments")


class ObservationProtocolForm(WorkForm):
    class Meta:
        model = Inspection
        fields = PROTOCOL_FIELDS

    def clean(self):
        data = super().clean()
        active = any(data.get(name) for name in PROTOCOL_FIELDS)
        if active and not self.instance.legacy_source:
            for name in ("protocol_number", "protocol_place", "observation_start", "observation_end"):
                if not data.get(name):
                    self.add_error(name, "Заполните реквизит для нового протокола осмотра.")
        start, end, signed = (data.get(name) for name in ("observation_start", "observation_end", "protocol_date"))
        if start and end and end < start:
            self.add_error("observation_end", "Окончание осмотра должно быть не раньше начала.")
        if signed and end and signed < end:
            self.add_error("protocol_date", "Протокол должен быть составлен не раньше окончания осмотра.")
        return data


class MandatoryVisitForm(WorkForm):
    class Meta:
        model = Inspection
        fields = MANDATORY_FIELDS

    def clean(self):
        data = super().clean()
        active = any(data.get(name) not in (None, "") for name in MANDATORY_FIELDS)
        if active and not self.instance.legacy_source and not data.get("mandatory_basis"):
            self.add_error("mandatory_basis", "Укажите основание нового обязательного профвизита.")
        start, end = data.get("mandatory_suspended_from"), data.get("mandatory_suspended_until")
        reason = data.get("mandatory_suspension_reason")
        if start or end or reason:
            for name in ("mandatory_suspended_from", "mandatory_suspended_until", "mandatory_suspension_reason"):
                if not data.get(name):
                    self.add_error(name, "Укажите причину и обе даты приостановления.")
        if start and end and end < start:
            self.add_error("mandatory_suspended_until", "Окончание приостановления должно быть не раньше начала.")
        return data
