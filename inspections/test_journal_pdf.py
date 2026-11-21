from datetime import date, datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import ConstructionObject, District, Expertise, Inspector, Organization, Permit
from correspondence.models import OutgoingLetter
from .journal_pdf import completion_notice_rows, inspection_rows, object_registration_rows, outgoing_rows, resolution_rows
from .models import AdminCase, Inspection, InspectionInspector, Notice


class JournalTests(TestCase):
    start = date(2025, 1, 1)
    end = date(2025, 1, 31)

    def test_access_report_selection(self):
        OutgoingLetter.objects.bulk_create([
            OutgoingLetter(number="A", date=self.start, text="Содержание", reply_note="Вх. 1"),
            OutgoingLetter(number="B", date=self.end),
            OutgoingLetter(number="C", date=date(2025, 2, 1)),
        ])
        letters = list(outgoing_rows(OutgoingLetter.objects.all(), self.start, self.end))
        self.assertEqual([row[0] for row in letters], ["A", "B"])
        self.assertEqual(letters[0][5], "Вх. 1")
        when = timezone.make_aware(datetime(2025, 1, 31, 23, 59))
        Inspection.objects.bulk_create([
            Inspection(number=42, date_start=when, result="Составлен акт"),
            Inspection(number=43, date_start=when, result="Составлен акт",
                       unscheduled_basis="Совместно с другим ведомством"),
            Inspection(number=44, date_start=when),
        ])
        rows = list(inspection_rows(Inspection.objects.all(), self.start, self.end))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][7], "42")
        AdminCase.objects.bulk_create([
            AdminCase(resolution_no="1", resolution_date=self.end, legacy_source="main",
                      legacy_extra={"ДатаПроверки": "2025-01-03 00:00:00", "ВходПисьмо": "Д-1"}),
            AdminCase(resolution_no="2", resolution_date=self.end, legacy_source="main",
                      legacy_extra={"ДатаПроверки": "2020-11-30 23:59:00"}),
        ])
        resolutions = list(resolution_rows(AdminCase.objects.all(), self.start, self.end))
        self.assertEqual([row[:3] for row in resolutions], [("1", "31.01.2025", "Д-1")])

    def test_journal_links_period_and_permissions(self):
        user = get_user_model().objects.create_user("reviewer", is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename="view_inspection"))
        self.client.force_login(user)
        inspection_url = reverse("admin:inspections_inspection_journal")
        outgoing_url = reverse("admin:correspondence_outgoingletter_journal")
        self.assertEqual(self.client.get(inspection_url).status_code, 403)
        self.assertEqual(self.client.get(outgoing_url).status_code, 403)
        user.user_permissions.add(*Permission.objects.filter(codename__in=("view_admincase", "view_outgoingletter")))
        listing = reverse("admin:correspondence_outgoingletter_changelist")
        self.assertContains(self.client.get(listing), outgoing_url)
        self.assertContains(self.client.get(outgoing_url, {"start": self.end, "end": self.start}), "раньше даты начала")
        for url in (inspection_url, outgoing_url, reverse("admin:inspections_admincase_journal")):
            with self.subTest(url=url):
                response = self.client.get(url, {"start": self.start, "end": self.end})
                self.assertEqual(response["Content-Type"], "application/pdf")
                self.assertTrue(response.content.startswith(b"%PDF-"))

    def test_journals_sort_registration_numbers_numerically(self):
        OutgoingLetter.objects.bulk_create([
            OutgoingLetter(number="316/01-13", date=self.start, legacy_extra={"Ном": "316"}),
            OutgoingLetter(number="39/01-13", date=self.start, legacy_extra={"Ном": "39"}),
            OutgoingLetter(number="2/01-13", date=self.start, legacy_extra={"Ном": "317"}),
            OutgoingLetter(number="40/01-13", date=self.start),
            OutgoingLetter(number="1/01-13", date=self.end),
        ])
        letters = outgoing_rows(OutgoingLetter.objects.all(), self.start, self.end)
        self.assertEqual([row[0] for row in letters], [
            "39/01-13", "40/01-13", "316/01-13", "2/01-13", "1/01-13",
        ])

        AdminCase.objects.bulk_create([
            AdminCase(resolution_no=number, resolution_date=when,
                      legacy_extra={"ДатаПроверки": "2025-01-01"})
            for number, when in [("10", self.end), ("2", self.end), ("2", self.start), ("б/н", self.end)]
        ])
        cases = resolution_rows(AdminCase.objects.all(), self.start, self.end)
        self.assertEqual([row[:2] for row in cases], [
            ("2", "01.01.2025"), ("2", "31.01.2025"), ("10", "31.01.2025"), ("б/н", "31.01.2025"),
        ])

    def test_object_registration_uses_case_opening_and_access_columns(self):
        district = District.objects.create(name="Район")
        organization = Organization.objects.create(short_name="Застройщик")
        inspector = Inspector.objects.create(full_name="Иванов Иван Иванович", name_with_initials="И.И. Иванов")
        obj = ConstructionObject.objects.create(
            district=district, developer=organization, inspector=inspector, name="Объект", address="Адрес",
            case_number="Д-1", case_started=self.end, program_date=self.start,
            legacy_extra={"НомИзвещНачало": "И-1", "ДатаИзвещНачало": "2025-01-08",
                          "РегНомУведомл": "Р-1", "ДатаУведомлен": "2025-01-09",
                          "РегНомПроектДок": "П-1", "ПроектРазработан": "Проектировщик", "НомПриказа": "ПР-1"},
        )
        Permit.objects.create(object=obj, seq=2, number="Второе")
        Permit.objects.create(object=obj, seq=1, number="РС-1", issue_date=self.start,
                              valid_until=self.end, issued_by="Орган")
        Expertise.objects.create(object=obj, kind=Expertise.Kind.ECOLOGICAL, conclusion="Другая экспертиза")
        Expertise.objects.create(object=obj, conclusion="Э-1", issued_by="Эксперт")
        ConstructionObject.objects.create(district=district, name="Без дела", start_date=self.start)

        self.assertEqual(list(object_registration_rows(ConstructionObject.objects.all(), self.start, self.end)), [
            ("1", "Д-1\nИ.И. Иванов", "Объект", "Адрес", "Застройщик",
             "РС-1 от 01.01.2025\nдо 31.01.2025\nОрган", "И-1 от 08.01.2025\nР-1 от 09.01.2025",
             "Э-1\nЭксперт\nШифр проекта: П-1\nРазработан: Проектировщик",
             "ПР-1 от 31.01.2025", "01.01.2025"),
        ])

    def test_object_registration_sorts_by_quarter_then_case_number(self):
        district = District.objects.create(name="Район")
        for number, opened in [
            ("20", date(2025, 1, 2)), ("10", date(2025, 3, 1)),
            ("01", date(2025, 4, 1)), ("99", date(2024, 12, 31)),
        ]:
            ConstructionObject.objects.create(
                district=district, name="Объект", case_number=number, case_started=opened,
            )
        rows = object_registration_rows(
            ConstructionObject.objects.all(), date(2024, 1, 1), date(2025, 12, 31),
        )
        self.assertEqual([row[1] for row in rows], ["99", "10", "20", "01"])

    def test_completion_notices_use_registered_details_from_inspections(self):
        when = timezone.make_aware(datetime(2025, 1, 31, 23, 59))
        first = Inspection.objects.create(date_start=when, legacy_extra={
            "НомИзвещОСроках": "И-2", "ДатаИзвещОСроках": "2024-12-05", "ДатарегИзвОСроках": "2024-12-10",
        })
        Inspection.objects.create(date_start=when, legacy_extra={"НомИзвещОСроках": "Без регистрации"})
        Inspection.objects.create(date_start=when, legacy_extra={
            "НомИзвещОСроках": "И-1", "ДатаИзвещОСроках": "2024-12-01",
            "РегистрНомИзвещОСроках": "Р-1", "ДатарегИзвОСроках": "2024-12-08",
        })
        Notice.objects.create(reg_date=self.start, reg_number="Из отдельного журнала")
        inspector = Inspector.objects.create(full_name="Иванов Иван Иванович", name_with_initials="И.И. Иванов")
        InspectionInspector.objects.create(inspection=first, inspector=inspector)

        rows = list(completion_notice_rows(Inspection.objects.all(), self.start, self.end))
        self.assertEqual([row[5:] for row in rows], [
            ("И-1 от 01.12.2024", "Р-1 от 08.12.2024", "31.01.2025"),
            ("И-2 от 05.12.2024", "10.12.2024", "31.01.2025"),
        ])
        self.assertEqual(rows[1][1], "И.И. Иванов")

    def test_new_journal_links_and_pdf_permissions(self):
        user = get_user_model().objects.create_user("registry-reader", is_staff=True)
        self.client.force_login(user)
        journals = [
            ("core_constructionobject", "journal", "view_constructionobject"),
            ("inspections_inspection", "journal_completion_notices", "view_inspection"),
        ]
        for model, route, permission in journals:
            with self.subTest(model=model):
                url = reverse(f"admin:{model}_{route}")
                self.assertEqual(self.client.get(url).status_code, 403)
                user.user_permissions.add(Permission.objects.get(codename=permission))
                self.assertContains(self.client.get(reverse(f"admin:{model}_changelist")), url)
                response = self.client.get(url, {"start": self.start, "end": self.end})
                self.assertEqual(response["Content-Type"], "application/pdf")
                self.assertTrue(response.content.startswith(b"%PDF-"))
