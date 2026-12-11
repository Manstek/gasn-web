from datetime import date

from django.db.models import Q


def supervised_objects(queryset, year):
    """Рабочая подборка по правилам встречи и границе даты из «Объекты2»."""
    return (queryset.filter(is_not_supervised=False, is_written_off=False, is_archived=False, archive_note="")
            .exclude(case_number="")
            .filter(Q(conclusion_date__isnull=True) | Q(conclusion_date__gt=date(year, 1, 1))))
