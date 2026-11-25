from django import forms

from core.models import Department, District, Inspector
from correspondence.models import IncomingLetter, LetterTemplate, OutgoingLetter

from .forms import LookupSelect, WorkForm
from .permissions import can_view


def incoming_label(letter):
    date = letter.reg_date.strftime("%d.%m.%Y") if letter.reg_date else "без даты регистрации"
    return f"Вх. № {letter.reg_no or letter.letter_no or '—'} · {date} · {letter.correspondent[:100]}"


class IncomingChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return incoming_label(obj)


class IncomingForm(WorkForm):
    class Meta:
        model = IncomingLetter
        fields = ("reg_no", "reg_date", "letter_no", "letter_date", "correspondent", "summary", "resolution",
                  "executor", "department", "district", "deadline", "completion_mark", "notes")
        labels = {"completion_mark": "Отметка об исполнении"}


class OutgoingForm(WorkForm):
    letter_template = forms.ModelChoiceField(label="Шаблон письма", queryset=LetterTemplate.objects.order_by("code"), required=False,
        help_text="Подстановка заменит обращение, текст и приложения в форме. Письмо сохраняется отдельной кнопкой.")
    reply_to = IncomingChoice(
        queryset=IncomingLetter.objects.all(), label="Ответ на входящее письмо", required=False,
        widget=LookupSelect("workplace:incoming_lookup", "Номер, отправитель или содержание входящего"))

    class Meta:
        model = OutgoingLetter
        fields = ("number", "date", "subject", "addressee", "addressee_position", "second_addressee",
                  "second_addressee_position", "greeting", "text", "attachments", "signed_by", "executor",
                  "department", "district", "locality", "street_type", "street", "house", "apartment",
                  "postal_code", "reply_to", "object", "reply_note")
        widgets = {"object": LookupSelect("workplace:object_lookup", "Название, адрес или номер дела объекта")}
        labels = {"reply_note": "Отметка «Ответ на»"}
        help_texts = {
            "reply_note": "Реквизиты входящего для печати в письме. Если поле пустое, сохраняется ссылка из оригинала; связь с входящим сама по себе текст не подставляет.",
            "signed_by": "Подписант для печати: укажите нужную должность и ФИО. Фиксированная подпись из старого бланка не подставляется.",
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_view(user, "correspondence.lettertemplate"):
            del self.fields["letter_template"]
        else:
            self.order_fields(["letter_template", *self.Meta.fields])
        for name, model in (("reply_to", "correspondence.incomingletter"), ("object", "core.constructionobject")):
            if not can_view(user, model):
                self.fields[name].disabled = True
                self.fields[name].help_text = "Для выбора другой записи необходим доступ к соответствующему разделу."
        if self.fields["reply_to"].disabled:
            self.fields["reply_to"].label_from_instance = lambda obj: f"Вх. № {obj}"


class LetterFilter(forms.Form):
    q = forms.CharField(label="Поиск", required=False, max_length=200,
                        widget=forms.TextInput(attrs={"placeholder": "Номер, адресат, отправитель или содержание"}))
    scope = forms.ChoiceField(label="Подборка", choices=(("all", "Все письма"), ("mine", "Мои письма")))
    executor = forms.ModelChoiceField(label="Исполнитель", queryset=Inspector.objects.order_by("full_name"), required=False)
    district = forms.ModelChoiceField(label="Район", queryset=District.objects.order_by("name"), required=False)
    department = forms.ModelChoiceField(label="Отдел", queryset=Department.objects.order_by("code"), required=False)
    start = forms.DateField(label="С даты", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(label="По дату", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    relation = forms.ChoiceField(label="Связь с ответом", required=False)

    def __init__(self, *args, incoming=True, see_related=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["start"].label = "Регистрация с" if incoming else "Дата письма с"
        self.fields["relation"].choices = (
            (("all", "Все"), ("with_reply", "Есть связанный ответ"), ("without_reply", "Без связанного ответа"),
             ("overdue", "Срок истёк, ответа нет")) if incoming else
            (("all", "Все"), ("linked", "Ответы на входящие"), ("unlinked", "Без связи с входящим")))
        if not see_related:
            del self.fields["relation"]

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["end"] < data["start"]:
            self.add_error("end", "Дата окончания должна быть не раньше даты начала.")
        return data
