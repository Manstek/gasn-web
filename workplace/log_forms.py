from django import forms
from core.models import ConstructionObject, Inspector
from inspections.models import Notice, Refusal, Suspension
from .forms import LookupSelect, WorkForm
from .permissions import can_view


class LogForm(WorkForm):
    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        for field, model in (("object", "core.constructionobject"), ("inspection", "inspections.inspection")):
            if field in self.fields and not can_view(user, model):
                self.fields[field].disabled = True
                self.fields[field].help_text = "Для изменения связи необходим доступ к этому разделу."


class NoticeForm(LogForm):
    class Meta:
        model = Notice
        fields = ("object", "inspector", "reg_number", "reg_date", "number", "date", "note")
        widgets = {"object": LookupSelect("workplace:object_lookup", "Название, адрес или номер дела объекта")}


class SuspensionForm(LogForm):
    class Meta:
        model = Suspension
        fields = ("object", "notice_date", "suspended_date", "resume_notice_date", "resumed_date", "conservation_order_date")
        widgets = {"object": LookupSelect("workplace:object_lookup", "Название, адрес или номер дела объекта")}


class RefusalForm(LogForm):
    class Meta:
        model = Refusal
        fields = ("object", "inspection", "number", "date", "approved_by", "requested_conclusion")
        widgets = {"object": LookupSelect("workplace:object_lookup", "Название, адрес или номер дела объекта"),
                   "inspection": LookupSelect("workplace:inspection_lookup", "Номер акта, дела или название объекта")}

    def clean(self):
        data = super().clean()
        obj, check = data.get("object"), data.get("inspection")
        if obj and check and check.object_id and obj.pk != check.object_id:
            if not self.instance.pk or "object" in self.changed_data or "inspection" in self.changed_data:
                self.add_error("inspection", "Выбранная проверка относится к другому объекту.")
        return data


class LogFilter(forms.Form):
    q = forms.CharField(label="Поиск", max_length=200, required=False)
    scope = forms.ChoiceField(label="Подборка", choices=(("all", "Все записи"), ("mine", "Мои записи")))
    object = forms.ModelChoiceField(queryset=ConstructionObject.objects.all(), required=False, widget=forms.HiddenInput)
    inspector = forms.ModelChoiceField(label="Инспектор", queryset=Inspector.objects.order_by("full_name"), required=False)
    date_field = forms.ChoiceField(label="Период по")
    start = forms.DateField(label="С даты", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(label="По дату", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, date_fields, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["date_field"].choices = date_fields

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["end"] < data["start"]:
            self.add_error("end", "Дата окончания должна быть не раньше даты начала.")
        return data
