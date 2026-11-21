from django import forms
from core.models import Inspector
from inspections.journal_admin import JournalPeriod


REPORT_NOTES = {
    "inspections-by-inspector": "Период по началу проверки. Отбор по основному проверяющему, как в Access.",
    "conclusions": "Период по дате заключения. Учитываются действующие и архивные объекты с номером дела; списанные объекты исключены.",
    "unpaid-fines": "Период по дате постановления. Положительный штраф без даты оплаты; дата проверки с 01.12.2020. Для перенесённых дел основание по Кодексу содержит «штраф», для новых — выбрано наказание «штраф». Сумма оплаты не участвует в отборе.",
    "unarchived-inspector": "Период по дате заключения, после 01.01.2017. Отметка передачи дела в архив не заполнена.",
    "unarchived": "Период по дате заключения, после 01.01.2017. Отметка передачи дела в архив не заполнена; признак «В архиве» сам по себе не исключает запись.",
}


class WorkJournalPeriod(JournalPeriod):
    inspector = forms.ModelChoiceField(label="Инспектор", queryset=Inspector.objects.order_by("full_name"), required=False)

    def __init__(self, *args, key, **kwargs):
        super().__init__(*args, **kwargs)
        if key not in REPORT_NOTES or key == "unarchived":
            del self.fields["inspector"]
        elif key in ("inspections-by-inspector", "unarchived-inspector"):
            self.fields["inspector"].required = True
