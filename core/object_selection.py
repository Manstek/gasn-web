from datetime import date

from django.db.models import Exists, OuterRef, Q
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Trim

from .models import LegacyRecord, LegacySource


def access_numbered_objects(queryset):
    """Основные несписанные объекты с номером дела по условию Access."""
    housing_numbers = (LegacyRecord.objects.filter(
        table="ОбъектыЖС", content_type__app_label="core", content_type__model="constructionobject",
        object_id=OuterRef("pk"),
    ).alias(housing_number=Trim(KeyTextTransform("НомерДела", "source_data")))
      .filter(housing_number=OuterRef("case_number")))
    # Дополненный при импорте номер ЖС не превращает исходный NULL в номер дела Access.
    supplemented = Q(legacy_source=LegacySource.MAIN, legacy_extra__НомерДела=None) & Q(Exists(housing_numbers))
    has_number = ~Q(case_number="") | Q(legacy_source=LegacySource.MAIN, legacy_extra__НомерДела="")
    return (queryset.filter(legacy_source__in=("", LegacySource.MAIN), is_written_off=False)
            .filter(has_number).exclude(supplemented))


def access_datetime_after_midnight(column, day):
    # Время в полях Access сохраняется в исходной строке.
    after_midnight = rf"^{day}[ T](?!00:00:00(?:\.0+)?$)[0-9]{{2}}:[0-9]{{2}}:[0-9]{{2}}"
    return Q(legacy_source=LegacySource.MAIN, **{f"legacy_extra__{column}__regex": after_midnight})


def access_register_objects(queryset, year):
    """Состав формы Access «Объекты» по представлению «Объекты2»."""
    cutoff = date(year, 1, 1)
    conclusion = (Q(conclusion_date__isnull=True) | Q(conclusion_date__gt=cutoff) |
                  (Q(conclusion_date=cutoff) & access_datetime_after_midnight("ДатаЗакл", cutoff)))
    return access_numbered_objects(queryset).filter(conclusion)


def access_inspector_in_directory():
    return Exists(LegacyRecord.objects.filter(
        table="Исполнители", content_type__app_label="core", content_type__model="inspector",
        object_id=OuterRef("inspector_id"),
    ))
