from django import forms
from django.db.models import Max
from django.urls import reverse_lazy

from core.models import ConstructionObject, District, Inspector, Permit
from correspondence.models import TextTemplate
from inspections.controlled_parties import party_details
from inspections.koap import ARTICLES
from inspections.models import (Inspection, InspectionInspector, InspectionParticipant,
                                MandatoryRequirement, ParticipantRole, Violation)


class LookupSelect(forms.Select):
    template_name = "workplace/widgets/lookup.html"

    def __init__(self, url_name, placeholder, attrs=None):
        super().__init__({"data-lookup": reverse_lazy(url_name), **(attrs or {})})
        self.placeholder = placeholder

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["placeholder"] = self.placeholder
        return context

    def optgroups(self, name, value, attrs=None):
        # Загружаем только выбранную запись, остальные доступны через поиск.
        options = [self.create_option(name, "", "---------", not any(value), 0)]
        try:
            selected = self.choices.queryset.filter(pk__in=[v for v in value if v])
            options.extend(self.create_option(name, obj.pk, self.choices.field.label_from_instance(obj), True, i + 1)
                           for i, obj in enumerate(selected))
        except (ValueError, TypeError):
            pass
        return [(None, options, 0)]


class OrganizationSelect(LookupSelect):
    def __init__(self, attrs=None):
        super().__init__("workplace:organization_lookup", "Поиск по названию или ИНН", attrs)


class WorkForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.DateTimeField):
                field.widget = forms.DateTimeInput(format="%Y-%m-%dT%H:%M:%S", attrs={"type": "datetime-local", "step": "1"})
                field.input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"]
            elif isinstance(field, forms.DateField):
                field.widget = forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
            elif isinstance(field.widget, forms.Textarea):
                field.widget.attrs["rows"] = 4


class ObjectForm(WorkForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["is_archived"].help_text = "Архивные объекты доступны через фильтр «Архив»."
        if self.instance.pk:
            self.initial["construction_class"] = self.instance.effective_construction_class

    class Meta:
        model = ConstructionObject
        fields = ("name", "address", "district", "case_number", "case_started", "inspector", "department",
                  "construction_class", "work_type", "risk_category", "cadastral_number", "developer", "customer",
                  "contractor", "designer", "start_date", "planned_date", "is_archived", "notes")
        widgets = {name: OrganizationSelect() for name in ("developer", "customer", "contractor", "designer")}


class TextTemplateChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.text


class InspectionForm(WorkForm):
    inspectors = forms.ModelMultipleChoiceField(
        label="Проверяющие", queryset=Inspector.objects.order_by("full_name"), required=False,
        help_text="Для выбора нескольких проверяющих удерживайте Ctrl.")
    subject_template = TextTemplateChoice(label="Готовый предмет КНМ", queryset=TextTemplate.objects.none(), required=False)
    documents_template = TextTemplateChoice(label="Готовый перечень документов", queryset=TextTemplate.objects.none(),
                                            required=False)

    class Meta:
        model = Inspection
        fields = ("number", "kind", "form", "date_start", "date_end", "act_date", "place", "documentary_address",
                  "program_date", "program_event", "time_spent", "subject_template", "program_subject",
                  "documents_template", "provided_documents", "subject", "order", "works_on_day", "text", "no_violations", "unfulfilled_prescription",
                  "proposals", "result", "prescription_deadline", "erknm_code", "notes", "is_archived")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["form"].label = "Вид КНМ"
        self.fields["form"].choices = [("", "---------"), ("onsite", "Выездная проверка"),
                                       ("documentary", "Документарная проверка")]
        self.fields["subject_template"].queryset = TextTemplate.objects.filter(
            kind=TextTemplate.Kind.INSPECTION_SUBJECT).order_by("text", "pk")
        self.fields["documents_template"].queryset = TextTemplate.objects.filter(
            kind=TextTemplate.Kind.DOCUMENT_LIST).order_by("text", "pk")
        if self.instance.pk:
            self.fields["inspectors"].initial = self.instance.inspectors.all()

    def clean(self):
        data = super().clean()
        start, end = data.get("date_start"), data.get("date_end")
        if start and end and end < start:
            self.add_error("date_end", "Окончание проверки должно быть не раньше её начала.")
        if data.get("form") == "documentary" and not self.instance.legacy_source and not data.get("documentary_address"):
            self.add_error("documentary_address", "Укажите место проведения документарной проверки для акта.")
        if data.get("subject_template"):
            data["program_subject"] = data["subject_template"].text
        if data.get("documents_template"):
            data["provided_documents"] = data["documents_template"].text
        return data

    def save_inspectors(self):
        selected = {inspector.pk for inspector in self.cleaned_data["inspectors"]}
        links = self.instance.inspector_links
        removed_primary = links.filter(seq=1).exclude(inspector_id__in=selected).exists()
        links.exclude(inspector_id__in=selected).delete()
        retained = list(links.order_by("seq", "pk"))
        existing = {link.inspector_id for link in retained}
        if removed_primary and retained and retained[0].seq != 1:
            retained[0].seq = 1
            retained[0].save(update_fields=["seq"])
        seq = max((link.seq for link in retained), default=0)
        for inspector in self.cleaned_data["inspectors"]:
            if inspector.pk not in existing:
                seq += 1
                InspectionInspector.objects.create(inspection=self.instance, inspector=inspector, seq=seq)


class RequirementChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.name


class ViolationForm(WorkForm):
    requirement = RequirementChoice(label="Обязательное требование",
                                    queryset=MandatoryRequirement.objects.order_by("name", "code"))
    violator = forms.ChoiceField(label="Кто нарушил", required=False)
    article_koap = forms.ChoiceField(label="Статья КоАП", required=False)

    class Meta:
        model = Violation
        fields = ("seq_no", "requirement", "wording", "violator", "article_koap",
                  "measures", "deadline", "fixed_date", "notes")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        issue = self.instance
        self.fields["requirement"].required = not (issue.pk and not issue.requirement_id)
        self.fields["wording"].required = not bool(issue.pk and issue.text and not issue.wording)
        parties = [("", "---------")]
        for party, org, participant, representative in party_details(issue.inspection):
            person = representative or participant
            if org or person:
                name = str(org) if org else str(person)
                parties.append((party.aliases[0], f"{party.label} · {name}"))
        self.fields["violator"].choices = self.with_previous(parties, issue.violator)
        self.fields["article_koap"].choices = self.with_previous(
            [("", "---------"), *((article, article) for article in ARTICLES)], issue.article_koap)

    @staticmethod
    def with_previous(choices, value):
        if value and value not in dict(choices):
            choices.append((value, value))
        return choices

    def save(self, commit=True):
        issue = super().save(commit=False)
        if not issue.legacy_source and issue.wording:
            issue.text = issue.wording
        if commit:
            issue.save()
        return issue


class PermitForm(WorkForm):
    class Meta:
        model = Permit
        fields = ("seq", "number", "issue_date", "valid_until", "extended_until", "issued_by")

    def clean_seq(self):
        seq = self.cleaned_data["seq"]
        if seq < 1:
            raise forms.ValidationError("Номер должен быть не меньше 1.")
        if Permit.objects.filter(object=self.instance.object, seq=seq).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Разрешение с таким порядковым номером уже есть у объекта.")
        return seq


PARTICIPANT_SLOTS = {
    "5": ("Представитель застройщика", ParticipantRole.DEVELOPER),
    "1": ("Представитель заказчика", ParticipantRole.CUSTOMER),
    "2": ("Представитель подрядчика", ParticipantRole.CONTRACTOR),
    "4": ("Представитель подрядчика 2", ParticipantRole.CONTRACTOR),
    "6": ("Представитель подрядчика 3", ParticipantRole.CONTRACTOR),
    "10": ("Реквизиты заказчика для акта", ParticipantRole.CUSTOMER),
    "11": ("Реквизиты подрядчика для акта", ParticipantRole.CONTRACTOR),
    "12": ("Реквизиты подрядчика 2 для акта", ParticipantRole.CONTRACTOR),
    "13": ("Реквизиты подрядчика 3 для акта", ParticipantRole.CONTRACTOR),
}


class ParticipantForm(WorkForm):
    slot = forms.ChoiceField(label="Участие в проверке")

    class Meta:
        model = InspectionParticipant
        fields = ("organization", "full_name", "position", "act_number", "order", "erknm_code")
        widgets = {"organization": OrganizationSelect()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [(key, label) for key, (label, _) in PARTICIPANT_SLOTS.items()]
        choices.append(("other", "Иное присутствующее лицо"))
        if self.instance.pk:
            current = str(self.instance.seq)
            if current not in PARTICIPANT_SLOTS:
                choices.append(("current", "Текущая роль: " + self.instance.get_role_display()))
                current = "current"
            self.fields["slot"].initial = current
        self.fields["slot"].choices = choices
        self.order_fields(["slot", *self.Meta.fields])

    def clean_slot(self):
        slot = self.cleaned_data["slot"]
        if slot in PARTICIPANT_SLOTS and (not self.instance.pk or int(slot) != self.instance.seq):
            if self.instance.inspection.participants.filter(seq=int(slot)).exclude(pk=self.instance.pk).exists():
                raise forms.ValidationError("Такой участник уже указан. Измените его в карточке проверки.")
        return slot

    def save(self, commit=True):
        obj = super().save(commit=False)
        slot = self.cleaned_data["slot"]
        if slot in PARTICIPANT_SLOTS:
            if not obj.pk or obj.seq != int(slot):
                obj.role = PARTICIPANT_SLOTS[slot][1]
            obj.seq = int(slot)
        elif slot == "other":
            obj.seq = max(20, (obj.inspection.participants.aggregate(value=Max("seq"))["value"] or 0) + 1)
            obj.role = ParticipantRole.OTHER
        if commit:
            obj.save()
        return obj


class RecordFilter(forms.Form):
    q = forms.CharField(label="Поиск", required=False, max_length=200,
                        widget=forms.TextInput(attrs={"placeholder": "Название, адрес или номер дела"}))
    scope = forms.ChoiceField(label="Ответственный", choices=(("all", "Все записи"), ("mine", "Мои записи")))
    status = forms.ChoiceField(label="Состояние", required=False)
    district = forms.ModelChoiceField(label="Район", queryset=District.objects.order_by("name"), required=False)
    start = forms.DateField(label="С даты", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(label="По дату", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    timing = forms.ChoiceField(label="Начало проверки", required=False,
                              choices=(("past", "Уже начались"), ("future", "Предстоят"), ("all", "Все даты")))
    archive = forms.ChoiceField(label="Проверки", required=False,
                               choices=(("active", "Вне архива"), ("archived", "Архив"), ("all", "Все")))
    year = forms.IntegerField(label="Отчётный год", min_value=1900, max_value=9999, required=False)

    def __init__(self, *args, kind="objects", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["status"].choices = (
            (("open", "Не устранены"), ("overdue", "Просрочены"), ("closed", "Устранены"), ("all", "Все"))
            if kind == "violations" else (("active", "Действующие"), ("archived", "Архив"), ("all", "Все")))
        if kind == "objects":
            self.fields["status"].label = "Подборка"
            self.fields["status"].choices = (("active", "Реестр Access"), ("archived", "Архив"), ("all", "Все"))
        if kind != "inspections":
            del self.fields["start"], self.fields["end"]
            del self.fields["timing"]
        if kind != "violations":
            del self.fields["archive"]
        if kind != "objects":
            del self.fields["year"]

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["end"] < data["start"]:
            self.add_error("end", "Дата окончания должна быть не раньше даты начала.")
        return data
