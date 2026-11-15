from datetime import date, datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from correspondence.models import OutgoingLetter
from .journal_pdf import inspection_rows, outgoing_rows, resolution_rows
from .models import AdminCase, Inspection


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
