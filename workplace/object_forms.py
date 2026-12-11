from core.models import ConstructionObject, Expertise
from .forms import OrganizationSelect, WorkForm


OBJECT_DETAIL_GROUPS = (
    ("Адрес и участники", ("residential_area", "okrug", "contractor2", "contractor3", "other_contractors")),
    ("Характеристики", ("work_type_raw", "financing", "ownership", "unit", "quantity", "floors", "material", "land_area", "built_area", "length", "other_characteristics")),
    ("Ввод и заключение", ("pos_date", "actual_date", "actual_area", "conclusion_number", "conclusion_date")),
    ("Дело и программа проверок", ("case_closed", "archive_note", "program_date", "program_corrected_date",
                                  "program_change_reason", "program_approver", "program_approver_position",
                                  "program_endorser", "program_endorser_position")),
    ("Реквизиты регистрации", ("assignment_number", "assignment_date", "start_notice_number", "start_notice_date",
                                "notification_number", "notification_date", "project_code", "project_author")),
    ("Состояние и отметки", ("is_not_supervised", "is_hazardous", "is_sez", "is_written_off", "state", "special_marks")),
)


class ObjectDetailsForm(WorkForm):
    class Meta:
        model = ConstructionObject
        fields = tuple(name for _, fields in OBJECT_DETAIL_GROUPS for name in fields)
        widgets = {"contractor2": OrganizationSelect(), "contractor3": OrganizationSelect()}


class ExpertiseForm(WorkForm):
    class Meta:
        model = Expertise
        fields = ("kind", "conclusion", "issued_by")
