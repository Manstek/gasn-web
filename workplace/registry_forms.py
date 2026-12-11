from django import forms
from django.utils import timezone

from core.models import ConstructionObject, District, Inspector
from inspections.act_pdf import PARTIES
from inspections.koap import article_key
from inspections.models import AdminCase, Inspection, PreventiveMeasure

from .forms import LookupSelect, OrganizationSelect, WorkForm
from .permissions import can_view


def inspection_label(check):
    date = timezone.localtime(check.date_start).strftime("%d.%m.%Y") if check.date_start else "без даты"
    obj = check.object.name[:100] if check.object else "без привязанного объекта"
    return f"Акт № {check.number or '—'} · {date} · {obj}"


class InspectionChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return inspection_label(obj)


class PreventiveForm(WorkForm):
    class Meta:
        model = PreventiveMeasure
        fields = ("kind", "form", "object", "organization", "inspector", "act_no", "act_date", "conducted_date",
                  "decision", "place", "act_place", "info", "consultation", "result", "result_text", "refusal",
                  "erknm_no", "erknm_date", "qr_code")
        widgets = {"object": LookupSelect("workplace:object_lookup", "Название, адрес или номер дела объекта"),
                   "organization": OrganizationSelect()}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_view(user, "core.constructionobject"):
            self.fields["object"].disabled = True
            self.fields["object"].help_text = "Для изменения связи нужен доступ к объектам."


class AdminCaseForm(WorkForm):
    inspection = InspectionChoice(
        label="Проверка", queryset=Inspection.objects.select_related("object"), required=False,
        widget=LookupSelect("workplace:inspection_lookup", "Номер акта, дела, ЕРКНМ или название объекта"))

    class Meta:
        model = AdminCase
        fields = ("case_no", "inspection", "inspector", "person_type", "respondent_role", "official", "legal_entity", "facts",
                  "article_koap", "protocol_no", "protocol_date", "protocol_time", "resolution_no", "resolution_date", "punishment",
                  "fine", "paid_amount", "paid_date", "prescription_no", "prescription_date", "prescription_deadline",
                  "decision_date", "extension_decision_date", "extended_until", "invitation_date", "invitation_time")
        widgets = {name: forms.TimeInput(format="%H:%M:%S", attrs={"type": "time", "step": "1"})
                   for name in ("invitation_time", "protocol_time")}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.can_read_violations = can_view(user, "inspections.violation") and can_view(user, "inspections.inspection")
        self.fields["article_koap"].help_text = "Если у выбранной стороны одна статья в нарушениях проверки, она подставится при сохранении."
        if not can_view(user, "inspections.inspection"):
            self.fields["inspection"].disabled = True
            self.fields["inspection"].help_text = "Для изменения связи нужен доступ к проверкам."
            self.fields["inspection"].label_from_instance = lambda check: str(check)

    def clean(self):
        data = super().clean()
        check = data.get("inspection")
        party = next((party for party in PARTIES if party.key == data.get("respondent_role")), None)
        if self.can_read_violations and check and party and not data.get("article_koap") and not self.instance.legacy_source:
            candidates = check.violations.exclude(article_koap="").values_list("violator", "article_koap")
            articles = {article_key(article): article for role, article in candidates
                        if role.strip().casefold().replace(" ", "") in party.aliases and article.strip()}
            if len(articles) == 1:
                data["article_koap"] = next(iter(articles.values()))
            elif len(articles) > 1 and data.get("protocol_no"):
                self.add_error("article_koap", "У стороны несколько статей. Укажите статью для этого протокола.")
        for name in ("fine", "paid_amount"):
            value = data.get(name)
            if value is not None and value < 0 and (not self.instance.pk or name in self.changed_data):
                self.add_error(name, "Сумма не может быть отрицательной.")
        return data


class RegistryFilter(forms.Form):
    object = forms.ModelChoiceField(queryset=ConstructionObject.objects.all(), required=False, widget=forms.HiddenInput)
    inspection = forms.ModelChoiceField(queryset=Inspection.objects.all(), required=False, widget=forms.HiddenInput)
    q = forms.CharField(label="Поиск", required=False, max_length=200,
                        widget=forms.TextInput(attrs={"placeholder": "Номер, объект или содержание"}))
    scope = forms.ChoiceField(label="Подборка", choices=(("all", "Все записи"), ("mine", "Мои записи")))
    inspector = forms.ModelChoiceField(label="Инспектор", queryset=Inspector.objects.order_by("full_name"), required=False)
    district = forms.ModelChoiceField(label="Район объекта", queryset=District.objects.order_by("name"), required=False)
    date_field = forms.ChoiceField(label="Период по")
    start = forms.DateField(label="С даты", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(label="По дату", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    kind = forms.CharField(label="Вид мероприятия", required=False, max_length=150)
    punishment = forms.ChoiceField(label="Наказание", required=False, choices=(("", "Все"), *AdminCase.Punishment.choices))
    payment = forms.ChoiceField(label="Указанные суммы", required=False, choices=(
        ("", "Все"), ("less", "Оплата меньше штрафа"), ("covered", "Оплата покрывает штраф"),
        ("unknown", "Сумма оплаты не указана")))

    def __init__(self, *args, preventive=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["date_field"].choices = (
            (("conducted_date", "Дата проведения"), ("act_date", "Дата акта")) if preventive else
            (("resolution_date", "Дата постановления"), ("protocol_date", "Дата протокола"),
             ("prescription_deadline", "Срок предписания"), ("extended_until", "Продлённый срок")))
        if preventive:
            del self.fields["punishment"], self.fields["payment"]
            del self.fields["inspection"]
        else:
            del self.fields["kind"]
            del self.fields["object"]

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["end"] < data["start"]:
            self.add_error("end", "Дата окончания должна быть не раньше даты начала.")
        return data
