from datetime import date

from django.db.models import Exists, OuterRef, Q
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Trim

from .models import LegacyRecord, LegacySource


def access_register_objects(queryset, year):
    """Состав формы Access «Объекты» по представлению «Объекты2»."""
    cutoff = date(year, 1, 1)
    housing_numbers = (LegacyRecord.objects.filter(
        table="ОбъектыЖС", content_type__app_label="core", content_type__model="constructionobject",
        object_id=OuterRef("pk"),
    ).alias(housing_number=Trim(KeyTextTransform("НомерДела", "source_data")))
      .filter(housing_number=OuterRef("case_number")))
    # Дополненный при импорте номер ЖС не превращает исходный NULL в номер дела Access.
    supplemented = Q(legacy_source=LegacySource.MAIN, legacy_extra__НомерДела=None) & Q(Exists(housing_numbers))
    has_number = ~Q(case_number="") | Q(legacy_source=LegacySource.MAIN, legacy_extra__НомерДела="")
    # В Access ДатаЗакл содержит время. В вебе оно сохраняется в исходной строке.
    after_midnight = rf"^{cutoff}[ T](?!00:00:00(?:\.0+)?$)[0-9]{{2}}:[0-9]{{2}}:[0-9]{{2}}"
    conclusion = (Q(conclusion_date__isnull=True) | Q(conclusion_date__gt=cutoff) |
                  Q(conclusion_date=cutoff, legacy_source=LegacySource.MAIN, legacy_extra__ДатаЗакл__regex=after_midnight))
    return (queryset.filter(legacy_source__in=("", LegacySource.MAIN), is_written_off=False)
            .filter(has_number, conclusion).exclude(supplemented))


def supervised_objects(queryset, year):
    """Подборка поднадзорных объектов для отчётности."""
    return (queryset.filter(is_not_supervised=False, is_written_off=False, is_archived=False, archive_note="")
            .exclude(case_number="")
            .filter(Q(conclusion_date__isnull=True) | Q(conclusion_date__gt=date(year, 1, 1))))
